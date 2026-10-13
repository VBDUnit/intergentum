# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл корневой комнаты процесса (бутстрап §16; концепт «Два режима», «Завершение»).

«Все модули загружены» → корневая: `--root_room=settings` — по `[root]` (тул или голый агент с задачей; роль —
публичной функцией модуля ролей, если он есть), стартовое сообщение — хвост argv от `stdin`; `--root_room=channel` —
по объекту `launch_params` из канала (таймаут — `[channel].launch_params_timeout_sec`); заказ со снимком (1.15д;
записка снимков §9.4) — мир поднимается из снимка загрузкой, корневая — комната без эмиттера с идентификатором заказа.
Неудача — оповещение и аварийное завершение с ненулевым кодом. Смерть корневой комнаты — штатное завершение процесса
с кодом 0 — кроме замены корневой горячей загрузкой снимка (`apply_snapshot` от родителя, `handlers/projection.py`).
"""
import asyncio

from sync.errors import WaitExhaustedError
from kernel.activities import ACTIVITY_DELETED_EVENT, MESSAGE_ADDED_EVENTS
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from modules.bootstrap import schema, state
from modules.bootstrap.handlers import projection

#: Код выхода процесса, когда корневую поднять не удалось (настройки, таймаут заказа, канал умер до заказа).
EXIT_ROOT_FAILED = 1
#: Модуль ролей и его публичная функция установки роли (мягкая зависимость, бутстрап §3; арх модуля ролей §8).
ROLES_MODULE = 'roles'
ROLES_SET = 'roles_set'


def on_room_deleted(payload):
    """Синхронный: удалена корневая комната — штатное завершение (повторы — без эффекта); обработчик мгновенен.
    Во время замены корневой снимком (предочистка замещения сносит прежнюю) — не повод."""
    if payload.activity_id == state.ROOM_ID and state.ROOM_ID is not None and not state.REPLACING_ROOT:
        _shutdown(0)
    return None


def _shutdown(code):
    """Взять право остановить процесс и поставить задачу остановки в цикл процесса — из любого потока (смерть
    корневой приходит синхронным обработчиком в потоке снёсшего: ТЗ 1.15ж, пакет 1.13, N-01); вернуть, взято ли
    право (повтор из другого потока — `False`, задача одна: B-05)."""
    if state.SHUTTING_DOWN.compare_exchange(0, 1) != 0:
        return False
    # Задача остановки — не в списке задач проекции: выгрузка модуля (шаг самой остановки) гасит проекцию, а
    # погасить остановку значило бы оборвать её посреди (канал вверх не дописан). Дверью контекста: контекст задачи
    # отсоединён от флагов обработчика-постановщика — иначе остановка умирала бы на гейте первого акта.
    state.STOPPER = state.CTX.kernel_spawn_task_non_atomic(_shutdown_async, code, name='shutdown')
    return True


async def _shutdown_async(code):
    """Штатная остановка ядра; последние сообщения корневой уходят наружу на стадии подготовки к выгрузке модуля —
    она у bootstrap последняя, после чужих модулей (`prepare_unload_async`)."""
    await state.CTX.kernel_shutdown_async(code)


async def prepare_unload_async():
    """Стадия «асинхронная подготовка к выгрузке» (арх 060; ТЗ 1.15ж, пакет 1.18: B-04): при любом источнике остановки
    (сигнал ОС у точки входа, смерть корневой, отказ корневой) писатель дописывает очередь вывода и выходит; ядро ждёт
    стадию до дедлайна выгрузки. Чужие модули к этому моменту уже выгружены — их финальные сообщения в очереди."""
    writer = state.WRITER
    if writer is None:
        return
    state.FINISHING.set(1)
    state.OUTBOX_SIGNAL.set()
    try:
        await writer.result_async(lambda: not writer.is_done())
    except WaitExhaustedError:
        pass                                        # писатель вышел между проверками — ждать нечего


async def on_all_loaded(payload):
    """Асинхронный: мир собран — поднять корневую и включить проекцию. Ядро встроено («dll»: конфигурации запуска нет)
    — молчать: корневую поднимет встроившая программа пинком `start_root_room`, если ей нужно."""
    ctx = state.CTX
    state.LOOP = asyncio.get_running_loop()
    if state.LAUNCH is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'bootstrap.embedded',
                                 'ядро встроено в программу: корневая сама не создаётся — её поднимает программа '
                                 'публичной функцией start_root_room')
        return
    if state.HANDLE is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'bootstrap.no_channel',
                                 'у процесса нет канала вверх: корневая не создаётся, проекции нет')
        return
    from kernel.launch_config import ROOT_ROOM_CHANNEL
    if state.LAUNCH.root_room == ROOT_ROOM_CHANNEL:
        if await _root_from_channel():
            _after_root_created()
        return
    try:
        await _start(state.SETTINGS.root, from_settings=True)
    except schema.RootStartError:
        return                                      # отказ уже оповещён CRITICAL, остановка поставлена


async def start_root_room(root=None):
    """Пинок встроившей программы: поднять корневую идемпотентно (вердикт по вопросу 1 отчёта 1.14)."""
    return await _start(schema.root_from(root) if root is not None else None, from_settings=False)


async def _start(root, *, from_settings):
    """Одно право поднять корневую на процесс: первый создаёт, остальные ждут его исхода; другой корень при живой
    корневой — ошибка. Цикл событий один — между захватом права и записью попытки нет `await`."""
    from sync.async_floor import AsyncManualResetEvent
    if state.START_CLAIM.compare_exchange(0, 1) != 0:
        done = state.START_DONE
        await done.wait(lambda: not done.try_wait() and state.CTX is not None)
        if state.START_ERROR is not None:
            raise schema.RootStartError(f'корневую не удалось создать: {state.START_ERROR}')
        if root is not None and state.START_ROOT is not None and root != state.START_ROOT:
            raise schema.RootStartError(f'корневая уже есть ({state.ROOM_ID.value}), поднята с другим корнем: '
                                        f'{state.START_ROOT}')
        return state.ROOM_ID
    done = state.START_DONE = AsyncManualResetEvent('bootstrap.start_done')
    state.START_ERROR = None
    state.START_ROOT = root if root is not None else state.SETTINGS.root
    try:
        await _root_from(state.START_ROOT)
    except Exception as error:                      # отказ создания любой природы — честно вызывающему
        state.START_ERROR = f'{type(error).__name__}: {error}'
        state.ROOM_ID = state.ROOT_ID = state.START_ROOT = None
        state.START_CLAIM.set(0)                    # право свободно: следующий пинок может попробовать снова
        done.set()
        if from_settings:
            _root_failed(error)                     # процесс без корневой — CRITICAL и аварийный выход
        raise schema.RootStartError(f'корневую не удалось создать: {state.START_ERROR}') from error
    _after_root_created()
    done.set()
    return state.ROOM_ID


def _after_root_created():
    """Корневая есть: досмотр ленты старта и проекция (если у процесса есть канал)."""
    if state.HANDLE is not None:
        projection.offer_startup_feed()
        _start_projection()


async def _root_from_channel():
    from kernel.channels.kinds import Finish
    from kernel.transport import TransportClosedError, TransportProtocolError
    ctx = state.CTX
    timeout = state.SETTINGS.channel.launch_params_timeout_sec
    try:
        item = await asyncio.wait_for(state.HANDLE.pop_owner_object_async(), timeout)
    except asyncio.TimeoutError:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.launch_params_timeout',
                                 f'объект launch_params не пришёл по каналу за {timeout} с — процесс без корневой '
                                 f'завершается')
        _shutdown(EXIT_ROOT_FAILED)
        return False
    except (TransportClosedError, TransportProtocolError) as error:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.launch_params_timeout',
                                 f'канал закрылся до объекта launch_params ({type(error).__name__}) — процесс без '
                                 f'корневой завершается')
        _shutdown(EXIT_ROOT_FAILED)
        return False
    if isinstance(item, Finish):
        _shutdown(0)                                # снесли раньше, чем заказали: штатно, корневой не было
        return False
    if state.START_CLAIM.compare_exchange(0, 1) != 0:
        return False                                # корневая уже поднята (быть не может: пинка у ребёнка нет)
    try:
        state.ROOM_ID, state.ROOT_ID = item.room_id, item.root_id
        if item.snapshot is not None:
            await load_world_from_parent(item.snapshot, item.room_id)
        else:
            ctx.kernel_create_launched_room_atomic(item)
    except Exception as error:                     # отказ создания любой природы — CRITICAL и аварийный выход
        _root_failed(error)
        return False
    return True


async def load_world_from_parent(snapshot, room_id):
    """Мир из снимка родителя (`ApplySnapshot`; записка снимков §9.4): фаза 1 вне замка, фаза 2 под замком; корневая —
    комната без эмиттера, её идентификатор обязан совпасть с заказом (`room_id`; при горячей загрузке — с корневой
    комнатой восстановленного мира, `None`). Отказ любой природы — исключение вызывающему, мир не тронут (фаза 1) либо
    остановлен на первой ошибке фазы 2 — как у любой загрузки снимка."""
    from kernel.entities.activity import ROOM
    ctx = state.CTX
    materialized = await ctx.kernel_materialize_snapshot_async(snapshot.i_frame, snapshot.p_frames, snapshot.bodies,
                                                              snapshot.params)
    roots = [activity for activity in materialized.activities if activity.room_id is None and activity.emitter_id is None]
    if len(roots) != 1 or roots[0].kind != ROOM:
        kinds = ', '.join(f'{activity.kind} {activity.identifier.value}' for activity in roots) or 'ничего'
        raise schema.RootStartError(f'в снимке от родителя должна быть ровно одна комната без эмиттера (корневая '
                                    f'процесса), на верхнем уровне — {kinds}')
    root_room = roots[0]
    if room_id is not None and root_room.identifier != room_id:
        raise schema.RootStartError(f'корневая комната снимка {root_room.identifier.value} не совпадает с заказом '
                                    f'родителя {room_id.value}')
    ctx.kernel_set_snapshot_long_atomic(materialized)
    state.ROOM_ID = root_room.identifier
    state.ROOT_ID = root_room.root_id


async def _root_from(root):
    """Корневая по описанию корня `RootSettings` (настройки `[root]` или пинок); отказ — исключение вызывающему."""
    from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message, ServiceAuthor
    ctx = state.CTX
    start = state.LAUNCH.start_message if state.LAUNCH is not None else ''
    start_messages = (Message((TextChunk(start),), author=ServiceAuthor.STDIN),) if start else ()
    if root.kind == schema.ROOT_TOOL:
        params = ToolLaunchParams(root.name, tuple(root.args.items()), start_messages=start_messages)
        state.ROOM_ID = ctx.kernel_create_tool_room_atomic(None, params, 'local')
    else:
        task = (Message((TextChunk(root.task),)),) if root.task else ()
        # CANON-QUESTION: селектор модели корневого агента (`[root].target_model`) не применяется — доделать вместе с
        # модулем инференса (у него не модели, а провайдеры: модель + подключение; настройки агента, возможно,
        # переедут из меты в служебное сообщение ленты агента). Вердикт архитектора по вопросу 3 отчёта 1.14.
        params = AgentActivityParams((), start_messages=task + start_messages)
        state.ROOM_ID = ctx.kernel_create_agent_room_atomic(None, params, 'local')
    state.ROOT_ID = ctx.kernel_get_activity_atomic(state.ROOM_ID).root_id
    if root.kind == schema.ROOT_AGENT and root.target_model:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.target_model_ignored',
                                 'селектор корневого агента ([root].target_model) пока не применяется — будет доделан '
                                 'вместе с модулем инференса (провайдеры)')
    if root.kind == schema.ROOT_AGENT and root.role:
        await _apply_role(root.role)


def _root_failed(error):
    state.CTX.kernel_notify_atomic(SEVERITY_CRITICAL, 'bootstrap.root_create_failed',
                                   f'корневую комнату не удалось создать: {type(error).__name__}: {error}')
    state.ROOM_ID = state.ROOT_ID = None
    _shutdown(EXIT_ROOT_FAILED)


async def _apply_role(role):
    """Роль голому агенту — публичной функцией модуля ролей по обязательной процедуре; нет модуля — голый агент."""
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(ROLES_MODULE):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.role_unavailable',
                                 f'роль «{role}» не установлена: модуля ролей нет — корневая остаётся голым агентом')
        return
    functions = {info.name: info.function_class
                 for info in ctx.kernel_get_module_public_functions_atomic(ROLES_MODULE)}
    kind = functions.get(ROLES_SET)
    if kind == FUNCTION_ASYNC:
        await ctx.kernel_call_module_function_async(ROLES_MODULE, ROLES_SET, state.ROOT_ID, role)
    elif kind == FUNCTION_NON_ATOMIC:
        ctx.kernel_call_module_function_non_atomic(ROLES_MODULE, ROLES_SET, state.ROOT_ID, role)
    elif kind == FUNCTION_ATOMIC:
        ctx.kernel_call_module_function_atomic(ROLES_MODULE, ROLES_SET, state.ROOT_ID, role)
    else:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.role_unavailable',
                                 f'роль «{role}» не установлена: у модуля ролей нет функции {ROLES_SET}')


#: Операции, добавляющие сообщение в ленту, — выход проекции (бутстрап §16 `after_message_added`): перечень ядра, из
#: объявлений операций, пачка в том числе (ТЗ 1.15ж, пакет 1.5).
ADD_EVENTS = MESSAGE_ADDED_EVENTS
#: Финал исполнения тула (финальное сообщение корневой-тула) и удаление активности (смерть корневой комнаты).
TOOL_FINISHED = 'tool_activity_finished_atomic'
ACTIVITY_DELETED = ACTIVITY_DELETED_EVENT


def _start_projection():
    spawn = state.CTX.kernel_spawn_task_non_atomic
    state.WRITER = spawn(projection.writer, name='writer')
    state.TASKS.extend((state.WRITER, spawn(projection.reader, name='reader'),
                        spawn(projection.owner_objects, name='owner_objects')))
