# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Корневая комната процесса и конец входа (записка `design_bootstrap_and_run.md` §3.2, §3.4, §3.5).

«Все модули загружены» → корневая: `--root_room=settings` — по `[root]` (тул или голый агент с задачей; роль —
публичной функцией модуля ролей, если он есть), стартовое сообщение — хвост argv от `stdin`; канала может и не быть —
корневая создаётся всё равно. `--root_room=channel` — по объекту `launch_params` из канала (дедлайн —
`[channel].launch_params_timeout_sec`); заказ со снимком — мир из снимка под удержанием Run. Встроенное ядро
(конфигурации запуска нет) корневую само не создаёт — её поднимает пинок `start_root_room` хозяина.

Конца Run здесь нет: Run кончается вместе с главной комнатой (ядро). Модуль останавливает процесс сам только при
отказе — корневую поднять не удалось, — с ненулевым кодом.
"""
from kernel.acts.names import CLOCK_ACT_NAME
from kernel.entities.activity import AGENT
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from modules.bootstrap import schema, state
from modules.bootstrap.handlers import projection
from sync.errors import WaitExhaustedError

#: Код выхода процесса, когда корневую поднять не удалось (настройки, заказ не пришёл, канал умер до заказа).
EXIT_ROOT_FAILED = 1
#: Модуль ролей и его публичная функция установки роли (мягкая зависимость; арх модуля ролей §8): `(активность, роль)`.
ROLES_MODULE = 'roles'
ROLES_SET = 'roles_set'
ROLES_SET_PARAMETERS = 2


def spawn(fn, *args, name):
    """Задача модуля дверью контекста; гасится при выгрузке."""
    handle = state.CTX.kernel_spawn_task_non_atomic(fn, *args, name=name)
    state.TASKS.append(handle)
    return handle


def _clock():
    """Монотонные секунды — атомарным актом (время — внешний мир)."""
    return state.CTX.kernel_get_act_atomic(CLOCK_ACT_NAME).run().value


def _alive():
    return state.CTX is not None and state.CTX.is_alive


def _fail(code, message, severity=SEVERITY_CRITICAL):
    """Корневой не будет: оповещение и остановка процесса с ненулевым кодом (Run без главной комнаты сам не кончится)."""
    state.CTX.kernel_notify_atomic(severity, code, message)
    spawn(state.CTX.kernel_shutdown_async, EXIT_ROOT_FAILED, name='root_failed')


# --- создание корневой ---

async def on_all_loaded(payload):
    """Асинхронный: мир собран — поднять корневую. Встроенное ядро — молчать: корневую поднимет пинок хозяина."""
    from kernel.launch_config import ROOT_ROOM_CHANNEL
    ctx = state.CTX
    if state.LAUNCH is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'bootstrap.embedded',
                                 'ядро встроено в программу: корневая сама не создаётся — её поднимает программа '
                                 'публичной функцией start_root_room')
        return
    if state.LAUNCH.root_room == ROOT_ROOM_CHANNEL:
        await _root_from_channel()
        return
    try:
        await start(state.SETTINGS.root, from_settings=True)
    except schema.RootStartError:
        return                                      # отказ уже оповещён CRITICAL, остановка поставлена


async def start_root_room(root=None):
    """Пинок встроившей программы: поднять корневую идемпотентно (вердикт по вопросу 1 отчёта 1.14)."""
    return await start(schema.root_from(root) if root is not None else None, from_settings=False)


async def start(root, *, from_settings):
    """Одно право поднять корневую на процесс: первый создаёт, остальные ждут его исхода; другой корень при живой
    корневой — ошибка."""
    from sync.async_floor import AsyncManualResetEvent
    mine = AsyncManualResetEvent('bootstrap.start_done')
    winner = state.START.compare_exchange(None, mine)
    if winner is not None:
        await winner.wait(_alive)
        if state.START_ERROR is not None:
            raise schema.RootStartError(f'корневую не удалось создать: {state.START_ERROR}')
        if root is not None and state.START_ROOT is not None and root != state.START_ROOT:
            raise schema.RootStartError(f'корневая уже есть ({state.ROOM_ID.value}), поднята с другим корнем: '
                                        f'{state.START_ROOT}')
        return state.ROOM_ID
    state.START_ERROR = None
    state.START_ROOT = root if root is not None else state.SETTINGS.root
    try:
        await _root_from(state.START_ROOT)
    except Exception as error:                      # отказ создания любой природы — честно вызывающему
        state.START_ERROR = f'{type(error).__name__}: {error}'
        state.ROOM_ID = state.START_ROOT = None
        state.START.set(None)                       # право свободно: следующий пинок может попробовать снова
        mine.set()
        if from_settings:
            _fail('bootstrap.root_create_failed', f'корневую комнату не удалось создать: {state.START_ERROR}')
        raise schema.RootStartError(f'корневую не удалось создать: {state.START_ERROR}') from error
    mine.set()
    return state.ROOM_ID


async def _root_from(root):
    """Корневая по описанию корня `RootSettings` (настройки `[root]` или пинок); отказ — исключение вызывающему."""
    from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message, ServiceAuthor
    ctx = state.CTX
    start_text = state.LAUNCH.start_message if state.LAUNCH is not None else ''
    start_messages = (Message((TextChunk(start_text),), author=ServiceAuthor.STDIN),) if start_text else ()
    if root.kind == schema.ROOT_TOOL:
        params = ToolLaunchParams(root.name, tuple(root.args.items()), start_messages=start_messages)
        room_id = ctx.kernel_create_tool_room_atomic(None, params, 'local')
        placed = 1 + len(start_messages)            # запись вызова + стартовые
    else:
        task = (Message((TextChunk(root.task),)),) if root.task else ()
        # CANON-QUESTION: селектор модели корневого агента (`[root].target_model`) не применяется — доделать вместе с
        # модулем инференса (у него не модели, а провайдеры: модель + подключение). Вердикт по вопросу 3 отчёта 1.14.
        params = AgentActivityParams((), start_messages=task + start_messages)
        room_id = ctx.kernel_create_agent_room_atomic(None, params, 'local')
        placed = len(task) + len(start_messages)
    state.ROOM_ID = room_id
    root_id = ctx.kernel_get_activity_atomic(room_id).root_id
    _project(root_id, placed)
    if root.kind == schema.ROOT_AGENT and root.target_model:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.target_model_ignored',
                                 'селектор корневого агента ([root].target_model) пока не применяется — будет доделан '
                                 'вместе с модулем инференса (провайдеры)')
    if root.kind == schema.ROOT_AGENT and root.role:
        await _apply_role(root_id, root.role)


def _project(root_id, placed):
    """Корневая есть: лента старта наружу и задачи проекции (если у процесса есть канал)."""
    if state.PROJECTION is None:
        return
    projection.offer_start_feed(root_id, placed)
    state.WRITER = spawn(state.PROJECTION.writer_async, name='writer')
    spawn(state.PROJECTION.reader_async, name='reader')
    spawn(owner_objects, name='owner_objects')


async def _root_from_channel():
    """Корень по заказу родителя: `launch_params` из канала до дедлайна; канала нет — корню неоткуда прийти."""
    from kernel.channels.kinds import Finish
    from kernel.transport import TransportClosedError, TransportProtocolError
    ctx = state.CTX
    if state.HANDLE is None:
        _fail('bootstrap.channel_closed', 'корень по каналу, а канала вверх у процесса нет — корню неоткуда прийти',
              SEVERITY_ERROR)
        return
    timeout = state.SETTINGS.channel.launch_params_timeout_sec
    waiter = spawn(state.HANDLE.pop_owner_object_async, name='launch_params')
    try:
        item = await waiter.result_within_async(timeout, _clock, alive=_alive)
    except WaitExhaustedError:
        waiter.cancel()
        _fail('bootstrap.launch_params_timeout', f'объект launch_params не пришёл по каналу за {timeout} с — процесс '
                                                 f'без корневой завершается', SEVERITY_ERROR)
        return
    except (TransportClosedError, TransportProtocolError) as error:
        _fail('bootstrap.channel_closed', f'канал закрылся до объекта launch_params ({type(error).__name__}) — процесс '
                                          f'без корневой завершается', SEVERITY_ERROR)
        return
    if isinstance(item, Finish):
        spawn(ctx.kernel_shutdown_async, 0, name='finished_before_order')   # снесли раньше заказа: корневой не было
        return
    if state.START.compare_exchange(None, True) is not None:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.root_already_started',
                                 'заказ корневой пришёл, а корневая уже поднята — заказ не исполнен')
        return
    try:
        if item.snapshot is not None:
            root_id = await load_world_from_parent(item.snapshot, item.room_id)
            placed = 0                               # мир из снимка: лента у родителя уже есть
        else:
            state.ROOM_ID = ctx.kernel_create_launched_room_atomic(item)
            root_id = ctx.kernel_get_activity_atomic(state.ROOM_ID).root_id
            placed = ctx.kernel_get_feed_length_atomic(root_id)
    except Exception as error:                      # отказ создания любой природы — CRITICAL и аварийный выход
        state.ROOM_ID = None
        _fail('bootstrap.root_create_failed', f'корневую комнату не удалось создать: {type(error).__name__}: {error}')
        return
    _project(root_id, placed)


async def load_world_from_parent(snapshot, room_id):
    """Мир из снимка родителя: фаза 1 вне замка, фаза 2 под замком внутри удержания Run (замещение сносит прежнюю
    главную — Run на это время не кончается). Корневых комнат в снимке может быть несколько: главной ядро ставит
    названную кадром, если она влита, иначе первую влитую (записка `design_bootstrap_and_run.md` §2.3); корневая
    процесса — главная. Заказанная родителем комната (`room_id`; при горячей загрузке — `None`) обязана быть среди
    корневых комнат снимка — проверка до вливания. Вернуть идентификатор корневой активности главной комнаты; отказ —
    исключение вызывающему, мир не тронут (фаза 1 и проверки) либо остановлен на первой ошибке фазы 2."""
    ctx = state.CTX
    materialized = await ctx.kernel_materialize_snapshot_async(snapshot.i_frame, snapshot.p_frames, snapshot.bodies,
                                                              snapshot.params)
    roots = _root_rooms(materialized)
    if not roots:
        raise schema.RootStartError('в снимке от родителя нет ни одной комнаты без эмиттера — корневой процессу '
                                    'взяться неоткуда')
    if room_id is not None and room_id not in roots:
        raise schema.RootStartError(f'заказанной родителем комнаты {room_id.value} нет среди корневых комнат снимка '
                                    f'({", ".join(room.value for room in roots)})')
    with ctx.kernel_hold_run_atomic('загрузка снимка от родителя'):
        ctx.kernel_set_snapshot_long_atomic(materialized)
    main_room = ctx.kernel_get_main_room_atomic()
    state.ROOM_ID = main_room
    return ctx.kernel_get_activity_atomic(main_room).root_id


def _root_rooms(materialized):
    """Комнаты без эмиттера на верхнем уровне, которые останутся после вливания: из записей I и рождённые хвостом P,
    без снесённых хвостом."""
    from kernel.entities.activity import ROOM
    from kernel.snapshots import records as frame_records

    def is_root(activity):
        return activity.kind == ROOM and activity.room_id is None and activity.emitter_id is None
    roots = [activity.identifier for activity in materialized.activities if is_root(activity)]
    for frame in materialized.tail:
        for entry in frame:
            if entry.label == frame_records.LABEL_ACTIVITY_CREATED and is_root(entry.fields[0]):
                roots.append(entry.fields[0].identifier)
            elif entry.label == frame_records.LABEL_ACTIVITY_REMOVED and entry.fields[0] in roots:
                roots.remove(entry.fields[0])
    return roots


async def _apply_role(root_id, role):
    """Роль голому агенту — публичной функцией модуля ролей по обязательной процедуре: модуль есть? функция есть?
    класс? сигнатура (два параметра: активность и роль)? Нет — голый агент с предупреждением."""
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(ROLES_MODULE):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.role_unavailable',
                                 f'роль «{role}» не установлена: модуля ролей нет — корневая остаётся голым агентом')
        return
    info = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(ROLES_MODULE)}.get(ROLES_SET)
    if info is None or parameter_count(info.signature) != ROLES_SET_PARAMETERS:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.role_unavailable',
                                 f'роль «{role}» не установлена: у модуля ролей нет функции {ROLES_SET}(активность, '
                                 f'роль) — {info.signature if info is not None else "функции нет"}')
        return
    if info.function_class == FUNCTION_ASYNC:
        await ctx.kernel_call_module_function_async(ROLES_MODULE, ROLES_SET, root_id, role)
    elif info.function_class == FUNCTION_NON_ATOMIC:
        ctx.kernel_call_module_function_non_atomic(ROLES_MODULE, ROLES_SET, root_id, role)
    elif info.function_class == FUNCTION_ATOMIC:
        ctx.kernel_call_module_function_atomic(ROLES_MODULE, ROLES_SET, root_id, role)


def parameter_count(signature):
    """Число параметров по словесной сигнатуре `(a, b, …)` дескриптора публичной функции."""
    inner = signature.strip()
    if inner.startswith('(') and ')' in inner:
        inner = inner[1:inner.index(')')]
    return len([part for part in inner.split(',') if part.strip()])


# --- конец входа ---

async def on_end_of_input_async():
    """Конец входа (записка §3.4): у дочернего процесса — всегда отмена или окончание и снос по таймауту (защита от
    сирот); у корня из настроек — по `[eof]`. Комната умирает вместе с корневой, Run — вместе с главной комнатой."""
    from kernel.launch_config import ROOT_ROOM_CHANNEL
    ctx = state.CTX
    room_id = ctx.kernel_get_main_room_atomic()
    if room_id is None or not ctx.kernel_activity_exists_atomic(room_id):
        return
    root = ctx.kernel_get_activity_atomic(ctx.kernel_get_activity_atomic(room_id).root_id)
    eof = state.SETTINGS.eof
    child = state.LAUNCH is not None and state.LAUNCH.root_room == ROOT_ROOM_CHANNEL
    if not child and eof.demolish_immediately:
        _demolish(room_id)
        return
    if root.kind == AGENT:
        if child or eof.finish_agent:
            _demolish(room_id)                      # корневую напрямую удалить ядро не даёт — эффект тот же
        return
    if child or eof.cancel_tool:
        await _cancel_then_demolish(room_id, root.id, eof.cancel_timeout, demolish=child or eof.demolish_after_cancel)


async def _cancel_then_demolish(room_id, root_id, timeout, *, demolish):
    """Отмена тела корня; не вышел за `timeout` секунд — снос комнаты (если `demolish`)."""
    canceller = spawn(state.CTX.kernel_delete_activity_async, root_id, True, name='cancel_root')
    try:
        await canceller.result_within_async(timeout, _clock, alive=_alive)
    except WaitExhaustedError:
        if demolish:
            state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.root_cancel_timeout',
                                           f'корень не вышел за {timeout} с после отмены на конце входа — снос комнаты')
            _demolish(room_id)


def _demolish(room_id):
    ctx = state.CTX
    if ctx.kernel_activity_exists_atomic(room_id):
        ctx.kernel_delete_room_long_atomic(room_id)


# --- владельческие объекты канала ---

async def owner_objects():
    """Владельческие объекты родителя: `finish` — снос корневой комнаты; `apply_snapshot` — горячая загрузка;
    неизвестное — WARNING. Ошибка разбора одного объекта — оповещение, задача живёт дальше (иначе `finish` после сбоя
    некому было бы разобрать)."""
    from kernel.channels.kinds import ApplySnapshot, Finish
    from kernel.transport import TransportClosedError, TransportProtocolError
    ctx = state.CTX
    while True:
        try:
            item = await state.HANDLE.pop_owner_object_async()
        except (TransportClosedError, TransportProtocolError):
            return
        if isinstance(item, Finish):
            room_id = ctx.kernel_get_main_room_atomic()
            if room_id is not None:
                _demolish(room_id)
            return
        if isinstance(item, ApplySnapshot):
            await apply_snapshot(item)
            continue
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.unknown_owner_object',
                                 f'владельческий объект неизвестного вида {type(item).__name__} — пропущен')


async def apply_snapshot(snapshot):
    """Горячая загрузка от родителя: мир замещается снимком под удержанием Run; исход — ответ родителю (вердикт 1(в)
    разбора: «применил» либо отказ с причиной — у родителя исключение, зеркало он перестраивает сам из того же
    снимка). Отказ любой природы — ещё и ERROR `bootstrap.apply_snapshot_failed`, мир живёт как жил."""
    ctx = state.CTX
    try:
        await load_world_from_parent(snapshot, None)
    except Exception as error:                      # любой отказ загрузки — громко и родителю, задача объектов жива
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.apply_snapshot_failed',
                                 f'снимок от родителя не применён: {type(error).__name__}: {error}')
        state.HANDLE.reply_to_owner_object(snapshot, error)
        return
    state.HANDLE.reply_to_owner_object(snapshot)


async def prepare_unload_async():
    """Подготовка к выгрузке (арх 060): писатель проекции дописывает очередь вывода и выходит; ядро ждёт стадию до
    дедлайна выгрузки. Падение писателя — оповещение, не проброс: выгрузка идёт дальше."""
    writer = state.WRITER
    if writer is None:
        return
    state.PROJECTION.finish()
    try:
        await writer.result_async(lambda: not writer.is_done())
    except WaitExhaustedError:
        pass                                        # писатель вышел между проверками — ждать нечего
    except Exception as error:                      # писатель упал — громко, выгрузка продолжается
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.writer_failed',
                                       f'писатель проекции упал: {type(error).__name__}: {error}')
