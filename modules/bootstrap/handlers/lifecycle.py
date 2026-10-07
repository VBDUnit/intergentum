# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл корневой комнаты процесса (бутстрап §16; концепт «Два режима», «Завершение»).

«Все модули загружены» → корневая: `--root_room=settings` — по `[root]` (тул или голый агент с задачей; роль —
публичной функцией модуля ролей, если он есть), стартовое сообщение — хвост argv от `stdin`; `--root_room=channel` —
по объекту `launch_params` из канала (таймаут — `[channel].launch_params_timeout_sec`). Неудача — оповещение и
аварийное завершение с ненулевым кодом. Смерть корневой комнаты — штатное завершение процесса с кодом 0.
"""
import asyncio

from sync.errors import WaitExhaustedError
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from modules.bootstrap import schema, state
from modules.bootstrap.handlers import projection

#: Код выхода процесса, когда корневую поднять не удалось (настройки, таймаут заказа, канал умер до заказа).
EXIT_ROOT_FAILED = 1
#: Модуль ролей и его публичная функция установки роли (мягкая зависимость, бутстрап §3; арх модуля ролей §8).
ROLES_MODULE = 'roles'
ROLES_SET = 'roles_set'


def on_room_deleted(payload):
    """Синхронный: удалена корневая комната — штатное завершение (повторы — без эффекта); обработчик мгновенен."""
    if payload.activity_id == state.ROOM_ID and state.ROOM_ID is not None:
        _shutdown(0)
    return None


def _shutdown(code):
    if state.SHUTTING_DOWN:
        return
    state.SHUTTING_DOWN = True
    from sync.tasks import spawn_task
    # Задача остановки — не в списке задач проекции: выгрузка модуля (шаг самой остановки) гасит проекцию, а
    # погасить остановку значило бы оборвать её посреди (канал вверх не дописан).
    state.STOPPER = spawn_task(lambda: _shutdown_async(code), name='bootstrap.shutdown')


async def _shutdown_async(code):
    """Последние сообщения корневой — наружу до остановки: писатель выписывает очередь и выходит, остановка его ждёт."""
    writer = state.WRITER
    if writer is not None:
        state.OUTBOX_SIGNAL.set()
        try:
            await writer.result_async(lambda: not writer.is_done())
        except WaitExhaustedError:
            pass                                    # писатель вышел между проверками — ждать нечего
    await state.CTX.kernel_shutdown_async(code)


async def on_all_loaded(payload):
    """Асинхронный: мир собран — поднять корневую и включить проекцию."""
    ctx = state.CTX
    if state.HANDLE is None:
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'bootstrap.no_channel',
                                 'у процесса нет канала вверх (ядро встроено): корневая не создаётся, проекции нет')
        return
    state.LOOP = asyncio.get_running_loop()
    from kernel.launch_config import ROOT_ROOM_CHANNEL
    launch = state.LAUNCH
    if launch is not None and launch.root_room == ROOT_ROOM_CHANNEL:
        created = await _root_from_channel()
    else:
        created = await _root_from_settings()
    if not created:
        return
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
    try:
        state.ROOM_ID, state.ROOT_ID = item.room_id, item.root_id
        ctx.kernel_create_launched_room_atomic(item)
    except Exception as error:                     # отказ создания любой природы — CRITICAL и аварийный выход
        _root_failed(error)
        return False
    return True


async def _root_from_settings():
    from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message, ServiceAuthor
    ctx = state.CTX
    root = state.SETTINGS.root
    start = state.LAUNCH.start_message if state.LAUNCH is not None else ''
    start_messages = (Message((TextChunk(start),), author=ServiceAuthor.STDIN),) if start else ()
    try:
        if root.kind == schema.ROOT_TOOL:
            params = ToolLaunchParams(root.name, tuple(root.args.items()), start_messages=start_messages)
            state.ROOM_ID = ctx.kernel_create_tool_room_atomic(None, params, 'local')
        else:
            task = (Message((TextChunk(root.task),)),) if root.task else ()
            # CANON-QUESTION: ключ меты селектора модели агента (`[root].target_model`) каноном модуля инференса не
            # назван — значение пока не применяется (оповещение ниже), вопрос в отчёте захода 1.14.
            params = AgentActivityParams((), start_messages=task + start_messages)
            state.ROOM_ID = ctx.kernel_create_agent_room_atomic(None, params, 'local')
        state.ROOT_ID = ctx.kernel_get_activity_atomic(state.ROOM_ID).root_id
    except Exception as error:                     # отказ создания любой природы — CRITICAL и аварийный выход
        _root_failed(error)
        return False
    if root.kind == schema.ROOT_AGENT and root.target_model:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.target_model_ignored',
                                 'селектор модели корневого агента ([root].target_model) пока не применяется')
    if root.kind == schema.ROOT_AGENT and root.role:
        await _apply_role(root.role)
    return True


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


#: Операции, добавляющие сообщение в ленту, — выход проекции (бутстрап §16 `after_message_added`).
ADD_EVENTS = ('after_kernel_add_message_atomic', 'after_kernel_insert_message_after_atomic',
              'after_kernel_insert_message_at_atomic', 'after_kernel_add_tool_call_message_atomic',
              'after_kernel_replace_or_add_message_atomic', 'after_kernel_add_message_if_absent_atomic')
#: Финал исполнения тула (финальное сообщение корневой-тула) и удаление активности (смерть корневой комнаты).
TOOL_FINISHED = 'tool_activity_finished_atomic'
ACTIVITY_DELETED = 'after_kernel_delete_activity_atomic'


def _start_projection():
    from sync.tasks import spawn_task
    state.WRITER = spawn_task(projection.writer, name='bootstrap.writer')
    state.TASKS.extend((state.WRITER, spawn_task(projection.reader, name='bootstrap.reader'),
                        spawn_task(projection.owner_objects, name='bootstrap.owner_objects')))
