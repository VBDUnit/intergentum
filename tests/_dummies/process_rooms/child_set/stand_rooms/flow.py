# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы стенда и сторона ребёнка процессной комнаты (фикстура теста ядра, ТЗ 1.14 §3 п.4)."""
import asyncio

from kernel.activities import MESSAGE_ADDED_EVENTS, added_messages
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.stand_rooms import state

DESCRIPTION = {'ru': 'тул стенда', 'en': 'stand tool'}
#: Сколько ждать объект `launch_params` от родителя (фикстура; у бутстрапа — его настройка).
LAUNCH_TIMEOUT = 30.0
#: Квант ожиданий фикстуры.
QUANTUM = 0.05
ADD_EVENTS = MESSAGE_ADDED_EVENTS


def _argument(name, optional=False):
    from kernel.tools import ToolArgument
    return ToolArgument(name, 'text', {'ru': f'аргумент {name}', 'en': f'argument {name}'}, optional=optional)


# --- тулы стенда (одни и те же у родителя и у ребёнка) ---

async def stand_answer(text):
    return f'ответ: {text}'


async def stand_answer_fat(size):
    """Ответ с бинарным чанком `size` байт, остуженным в своп ребёнка: соседу на той же машине тело не меньше порога
    уезжает ссылкой на файл, и это последнее сообщение корневой перед концом потока (стенд пакета 1.2 ТЗ 1.15ж)."""
    from kernel.blocks import PLACEMENT_OWN_FILE
    chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(fat_pattern(int(size)), extension='bin',
                                                                   want_cold=True)
    while chunk.body_location_atomic().placement != PLACEMENT_OWN_FILE:   # остывание — фоновая операция менеджера
        await asyncio.sleep(QUANTUM)
    return Message((chunk, TextChunk('толстый ответ')))


def fat_pattern(size):
    return (bytes(range(256)) * (size // 256 + 1))[:size]


async def stand_hang():
    """Висит, пока комнату не снесут или процесс не убьют (сценарии сноса и краха)."""
    while True:
        await asyncio.sleep(QUANTUM)


async def stand_wait_wave():
    """Сообщает вверх «готов» волной и ждёт волну `stand.ping` (сценарий рассылки по дереву глубины 3)."""
    from kernel.channels import BROADCAST_ARRIVED
    from kernel.events import FORM_SYNC
    got = []
    ctx = state.CTX
    subscription = ctx.kernel_subscribe_atomic(
        BROADCAST_ARRIVED, lambda payload: got.append(payload.kind) if payload.kind == 'stand.ping' else None,
        FORM_SYNC)
    try:
        ctx.kernel_broadcast_atomic('stand.ready', None)
        while not got:
            await asyncio.sleep(QUANTUM)
    finally:
        ctx.kernel_unsubscribe_atomic(subscription)
    return 'pong'


async def stand_nest():
    """Корень ребёнка, который сам заводит процессную комнату (внук) с корнем `stand_wait_wave` и ждёт её."""
    from kernel.entities.activity import ToolLaunchParams
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    room_id = ctx.kernel_create_tool_room_atomic(me, ToolLaunchParams('stand_wait_wave'), 'process')
    await ctx.kernel_wait_activity_gone_async(room_id)
    return 'nest done'


async def stand_write_fat(name):
    """Толстая глобальная переменная из ребёнка: заявка корню на свой кластер едет волной вверх."""
    value = [chr(97 + index) * 30_000 for index in range(7)]
    state.CTX.kernel_global_set_atomic(name, value)
    return 'записано'


async def stand_fill(prefix, count):
    """Много переменных из ребёнка: пополнение пула кусков корнем."""
    for index in range(int(count)):
        state.CTX.kernel_global_set_atomic(f'{prefix}{index}', chr(97 + index % 26) * 20_000)
    return 'заполнено'


async def stand_hold_lock(seconds):
    """Взять мировой лок (грант у арбитра корня по волне), подержать, отпустить; вехи — в ленту (стенд 1.15а)."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    token = await ctx.kernel_world_lock_acquire_async(LAUNCH_TIMEOUT)
    me.add_message_atomic(Message((TextChunk('granted'),)))
    await asyncio.sleep(float(seconds))
    await ctx.kernel_world_lock_release_async(token)
    return 'released'


async def stand_hang_named(name):
    """Назвать свою корневую и свой pid глобальными переменными `name` / `name_pid`, затем висеть до сноса."""
    from kernel.acts import names as act_names
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    ctx.kernel_global_set_atomic(name, me.id.value)
    ctx.kernel_global_set_atomic(name + '_pid', ctx.kernel_get_act_atomic(act_names.PID_ACT_NAME).run().value)
    while True:
        await asyncio.sleep(QUANTUM)


async def _wait_flag_async(flag):
    """Ждать, пока тест (родитель) заведёт глобальную переменную `flag`: условие вместо сна."""
    ctx = state.CTX
    while not ctx.kernel_global_exists_atomic(flag):
        await asyncio.sleep(QUANTUM)


async def stand_lock_hold_until(flag):
    """Взять мировой лок (очередь арбитра корня), отметить «granted» и держать, пока родитель не заведёт переменную
    `flag`; затем отпустить (стенд очереди и FIFO мирового лока)."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    token = await ctx.kernel_world_lock_acquire_async(LAUNCH_TIMEOUT)
    me.add_message_atomic(Message((TextChunk('granted'),)))
    await _wait_flag_async(flag)
    await ctx.kernel_world_lock_release_async(token)
    return 'released'


async def stand_lock_queue_timeout(seconds):
    """Встать в очередь арбитра с коротким таймаутом ожидания гранта: не дождался — отзыв запроса вверх и исход
    «timeout» (стенд отзыва); грант пришёл — отпустить его и доложить «granted»."""
    from kernel.world_lock import WorldLockTimeoutError
    ctx = state.CTX
    try:
        token = await ctx.kernel_world_lock_acquire_async(float(seconds))
    except WorldLockTimeoutError:
        return 'timeout'
    await ctx.kernel_world_lock_release_async(token)
    return 'granted'


async def stand_lock_hold_unreleased(flag, deadline):
    """Взять мировой лок с коротким дедлайном операции и не отпускать, пока родитель не заведёт переменную `flag`;
    потом отпустить протухший грант — отказ арбитра (чужой токен) доложить исходом «stale» (стенд протухания)."""
    from kernel.world_lock import WorldLockTokenError
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    token = await ctx.kernel_world_lock_acquire_async(LAUNCH_TIMEOUT, float(deadline))
    me.add_message_atomic(Message((TextChunk('granted'),)))
    await _wait_flag_async(flag)
    try:
        await ctx.kernel_world_lock_release_async(token)
    except WorldLockTokenError:
        return 'stale'
    return 'released'


async def stand_beat(name):
    """Пульс мира: переменная `name` растёт каждый квант, пока цикл ребёнка жив. Мир стоит под «замри» — пульс
    стоит вместе с ним (пишет атомарная операция, ей нужен замок), и сдвинулся он ровно тогда, когда мир оттаял."""
    ctx = state.CTX
    count = 0
    while True:
        count += 1
        ctx.kernel_global_set_atomic(name, count)
        await asyncio.sleep(QUANTUM)


async def stand_nest_named():
    """Корень ребёнка, заводящий процессную комнату-внука с корнем `stand_hang_named('grand_root_id')` и ждущий
    волну `stand.ping`, чтобы снести её (стенд мирового лока на дереве из трёх миров)."""
    from kernel.channels import BROADCAST_ARRIVED
    from kernel.entities.activity import ToolLaunchParams
    from kernel.events import FORM_SYNC
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic().id
    room_id = ctx.kernel_create_tool_room_atomic(me, ToolLaunchParams('stand_hang_named', (('name', 'grand_root_id'),)),
                                                 'process')
    got = []
    subscription = ctx.kernel_subscribe_atomic(
        BROADCAST_ARRIVED, lambda payload: got.append(payload.kind) if payload.kind == 'stand.ping' else None, FORM_SYNC)
    try:
        while not got:
            await asyncio.sleep(QUANTUM)
    finally:
        ctx.kernel_unsubscribe_atomic(subscription)
    ctx.kernel_delete_room_long_atomic(room_id)
    await ctx.kernel_wait_activity_gone_async(room_id)
    return 'nest done'


def configure_agent(agent, **arguments):
    agent.add_message_atomic(Message((TextChunk(f'задача: {arguments["task"]}'),)))
    return True


def register_tools(ctx):
    from kernel.tools import RoomAgentRootCreateParameters
    ctx.kernel_register_tool_atomic('stand_answer', stand_answer, DESCRIPTION, (_argument('text'),), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_answer_fat', stand_answer_fat, DESCRIPTION, (_argument('size'),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_hang', stand_hang, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_wait_wave', stand_wait_wave, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_nest', stand_nest, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_write_fat', stand_write_fat, DESCRIPTION, (_argument('name'),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_fill', stand_fill, DESCRIPTION, (_argument('prefix'), _argument('count')),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_hold_lock', stand_hold_lock, DESCRIPTION, (_argument('seconds'),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_hang_named', stand_hang_named, DESCRIPTION, (_argument('name'),),
                                    external=True, default_timeout=0)   # `sys.pid` — акт: нужен флаг (арх 044 §3)
    ctx.kernel_register_tool_atomic('stand_nest_named', stand_nest_named, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_lock_hold_until', stand_lock_hold_until, DESCRIPTION, (_argument('flag'),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_lock_queue_timeout', stand_lock_queue_timeout, DESCRIPTION,
                                    (_argument('seconds'),), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_lock_hold_unreleased', stand_lock_hold_unreleased, DESCRIPTION,
                                    (_argument('flag'), _argument('deadline')), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_beat', stand_beat, DESCRIPTION, (_argument('name'),), default_timeout=0)
    root = RoomAgentRootCreateParameters(configure_agent, isolation_argument='isolation', allow_local=True,
                                         allow_process=True)
    ctx.kernel_register_agent_room_tool_atomic('stand_agent_room', DESCRIPTION,
                                               (_argument('isolation', True), _argument('task')), root,
                                               default_timeout=0)


# --- сторона ребёнка ---

#: Потолок очереди вверх фикстуры: заведомо больше любого сценария стенда; полна — отказ новому с ошибкой теста.
OUTBOX_LIMIT = 1992


def _overflowed(limit, _evicted):
    raise AssertionError(f'фикстура: очередь вверх ({limit}) полна — сценарий стенда больше потолка')


def _not_sent(message, error):
    raise AssertionError(f'фикстура: сообщение {message.id.value} не уложилось — {type(error).__name__}: {error}')


def _projection():
    from kernel.channels.projection import OVERFLOW_REFUSE_NEW, FeedProjection, OutboxPolicy, ProjectionReports
    return FeedProjection('stand_rooms', policy=OutboxPolicy(OUTBOX_LIMIT, OVERFLOW_REFUSE_NEW),
                          reports=ProjectionReports(overflow=_overflowed, not_sent=_not_sent),
                          alive=lambda: state.CTX.is_alive, quantum=QUANTUM, deliver=_add_from_channel,
                          channel=state.HANDLE)


def _on_root_feed_added(payload):
    """Выход проекции: добавленное в ленту корневой — в очередь вверх; положенное входом проекции она не вернёт."""
    for activity_id, message in added_messages(payload):
        if activity_id in (state.ROOM_ID, state.ROOT_ID):
            _enqueue(message)
    return None


def _enqueue(message):
    if message.id not in state.SENT:
        state.SENT.add(message.id)
        state.PROJECTION.offer(message)


def _on_tool_finished(payload):
    """Финальное сообщение тула кладётся без событий «добавлено» (арх 020 §2 шаг 3): у корневой-тула его берёт
    событие «завершила исполнение» — последнее сообщение общей ленты."""
    if payload.activity_id != state.ROOT_ID:
        return None
    length = state.CTX.kernel_get_feed_length_atomic(state.ROOM_ID)
    if length:
        _enqueue(state.CTX.kernel_get_message_at_atomic(state.ROOM_ID, length - 1))
    return None


def _on_room_deleted(payload):
    if payload.activity_id == state.ROOM_ID and not state.SHUTTING_DOWN:
        state.SHUTTING_DOWN = True
        # Дверью контекста (арх 060): из синхронного обработчика под замком — отсоединённый контекст задачи, иначе
        # остановка умирала бы на гейте первого акта (ТЗ 1.15ж, пакет 1.13, N-01).
        state.CTX.kernel_spawn_task_non_atomic(_shutdown, name='shutdown')
    return None


async def _shutdown():
    """Выписать очередь вверх (финиш писателя проекции) и остановить процесс."""
    from sync.errors import WaitExhaustedError
    writer = state.WRITER
    if writer is not None:
        state.PROJECTION.finish()
        try:
            await writer.result_async(lambda: not writer.is_done())
        except WaitExhaustedError:
            pass                                    # писатель вышел между проверками — ждать нечего
    await state.CTX.kernel_shutdown_async(0)


def _add_from_channel(message):
    return state.CTX.kernel_add_message_if_absent_atomic(state.ROOM_ID, message)


def _delete_root_room():
    if state.ROOM_ID is not None and state.CTX.kernel_activity_exists_atomic(state.ROOM_ID):
        state.CTX.kernel_delete_room_long_atomic(state.ROOM_ID)


async def _reader():
    """Вход: сообщение родителя — в ленту под флагом проекции (`pump_in`: наружу не вернётся); реакции фикстуры
    («стоп» — снос корневой, «привет…» — эхо) — уже вне флага: эхо уходит вверх. Конец потока: родитель ушёл —
    сирота самоликвидируется."""
    from kernel.transport import TransportClosedError
    while True:
        try:
            message = await state.HANDLE.pop_message_async()
        except TransportClosedError:
            _delete_root_room()
            return
        state.PROJECTION.pump_in(message)
        texts = [chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')]
        if texts == ['стоп']:
            _delete_root_room()
            return
        if texts and texts[0].startswith('привет'):
            state.CTX.kernel_add_message_atomic(state.ROOM_ID, Message((TextChunk(f'эхо: {texts[0]}'),)))


async def _owner_objects():
    from kernel.channels.kinds import Finish
    from kernel.transport import TransportClosedError
    while True:
        try:
            item = await state.HANDLE.pop_owner_object_async()
        except TransportClosedError:
            return
        if isinstance(item, Finish):
            _delete_root_room()
            return


async def on_all_loaded(payload):
    from kernel.events import FORM_SYNC
    ctx = state.CTX
    from kernel.transport import TransportClosedError, TransportProtocolError
    try:
        launch = await asyncio.wait_for(state.HANDLE.pop_owner_object_async(), LAUNCH_TIMEOUT)
    except (TransportClosedError, TransportProtocolError):   # канал умер до заказа (мусор, обрыв): честно выйти с ошибкой
        await ctx.kernel_shutdown_async(1)
        return
    state.PROJECTION = _projection()                # до подписок: обработчик кладёт в неё с первого события
    for name in ADD_EVENTS:
        ctx.kernel_subscribe_atomic(name, _on_root_feed_added, FORM_SYNC)
    ctx.kernel_subscribe_atomic('after_kernel_delete_activity_atomic', _on_room_deleted, FORM_SYNC)
    ctx.kernel_subscribe_atomic('tool_activity_finished_atomic', _on_tool_finished, FORM_SYNC)
    state.ROOM_ID, state.ROOT_ID = launch.room_id, launch.root_id
    ctx.kernel_create_launched_room_atomic(launch)
    spawn = state.CTX.kernel_spawn_task_non_atomic
    state.WRITER = spawn(state.PROJECTION.writer_async, name='writer')
    spawn(_reader, name='reader')
    spawn(_owner_objects, name='owner_objects')
    return None
