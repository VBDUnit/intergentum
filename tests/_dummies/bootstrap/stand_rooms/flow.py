# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы стенда процессных комнат (фикстура теста ядра, ТЗ 1.14 §3 п.4): одни и те же у родителя и у ребёнка; сторону
канала у ребёнка держит настоящий bootstrap (записка `design_bootstrap_and_run.md` §4)."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.stand_rooms import state

DESCRIPTION = {'ru': 'тул стенда', 'en': 'stand tool'}
#: Сколько тул стенда стоит в очереди за мировым локом (фикстура): на порядок больше честного ожидания в стенде.
LOCK_QUEUE_TIMEOUT = 30.0
#: Квант ожиданий фикстуры.
QUANTUM = 0.05


def _argument(name, optional=False):
    from kernel.tools import ToolArgument
    return ToolArgument(name, 'text', {'ru': f'аргумент {name}', 'en': f'argument {name}'}, optional=optional)


async def stand_answer(text):
    return f'ответ: {text}'


async def stand_answer_fat(size):
    """Ответ с бинарным чанком `size` байт, остуженным в своп ребёнка: соседу на той же машине тело не меньше порога
    уезжает ссылкой на файл, и это последнее сообщение корневой перед концом потока (стенд пакета 1.2 ТЗ 1.15ж)."""
    from kernel.blocks import PLACEMENT_OWN_FILE
    chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(fat_pattern(int(size)), extension='bin',
                                                                   want_cold=True)
    while chunk.body_location().placement != PLACEMENT_OWN_FILE:   # остывание — фоновая операция менеджера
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
    token = await ctx.kernel_world_lock_acquire_async(LOCK_QUEUE_TIMEOUT)
    me.feed.add_message_atomic(Message((TextChunk('granted'),)))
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
    token = await ctx.kernel_world_lock_acquire_async(LOCK_QUEUE_TIMEOUT)
    me.feed.add_message_atomic(Message((TextChunk('granted'),)))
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
    token = await ctx.kernel_world_lock_acquire_async(LOCK_QUEUE_TIMEOUT, float(deadline))
    me.feed.add_message_atomic(Message((TextChunk('granted'),)))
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
    agent.feed.add_message_atomic(Message((TextChunk(f'задача: {arguments["task"]}'),), author=agent.id))
    return True


# --- имитация отклика (вместо инференса): корневая главной комнаты — агент или тул этого модуля — отвечает на вход ---

def on_feed_added(payload):
    """Синхронный: сообщение от `stdin` в ленту корневой главной комнаты (агент или тул этого модуля) — реакция задачей
    («привет…» — эхо от имени корневой, чтобы ушло вверх; «стоп» — снос комнаты; «тул имя к=з …» — запуск тула;
    «тул+ имя к=з …» — запуск тула и его ответ эхом от корневой: ответ тула в мире ребёнка иначе не виден сверху)."""
    from kernel.activities import added_messages
    from kernel.entities.activity import AGENT
    from kernel.entities.message import ServiceAuthor
    ctx = state.CTX
    room_id = ctx.kernel_get_main_room_atomic()
    if room_id is None or not ctx.kernel_activity_exists_atomic(room_id):
        return None
    root = ctx.kernel_get_activity_atomic(ctx.kernel_get_activity_atomic(room_id).root_id)
    if root.kind != AGENT and getattr(root, 'tool_owner', None) != ctx.module_name:
        return None                                 # чужой тул-корень (например, boot_echo) отвечает сам
    for activity_id, message in added_messages(payload):
        if activity_id in (room_id, root.id) and message.author is ServiceAuthor.STDIN:
            texts = [chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')]
            if texts:
                ctx.kernel_spawn_task_non_atomic(_answer, room_id, root.id, texts[0], name='agent_answer')
    return None


async def _answer(room_id, root_id, text):
    ctx = state.CTX
    if not ctx.kernel_activity_exists_atomic(room_id):
        return
    if text == 'стоп':
        ctx.kernel_delete_room_long_atomic(room_id)
    elif text == 'последние слова':
        from kernel.notifications import SEVERITY_ERROR
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'stand_rooms.last_words', 'последние слова комнаты')
    elif text == 'заполнить stderr':
        # Внешний конец трубы держит стенд. Заполняем до подтверждения ОС и возвращаем
        # блокирующий режим до вызова настоящего оповещения.
        from tests._support.world import fill_pipe
        from kernel.notifications import SEVERITY_ERROR
        fill_pipe(2)
        from kernel.channels import BROADCAST_ARRIVED
        from kernel.events import FORM_SYNC

        def query(event):
            if event.kind == 'stand.query_pause':
                ctx.kernel_broadcast_atomic('stand.pause_seen', ctx.kernel_is_world_paused_atomic())

        async def echo(request):
            return request.payload

        ctx.kernel_register_request_handler_atomic('stand_rooms.echo', echo)
        ctx.kernel_subscribe_atomic(BROADCAST_ARRIVED, query, FORM_SYNC)
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'stand_rooms.pipe_full', 'ошибка ребёнка')
        ctx.kernel_global_set_atomic('stand_pipe_full', True)
        ctx.kernel_add_message_atomic(root_id, Message((TextChunk('труба заполнена'),), author=root_id))
    elif text.startswith('привет'):
        ctx.kernel_add_message_atomic(root_id, Message((TextChunk(f'эхо: {text}'),), author=root_id))
    elif text.startswith('тул+ '):
        await _run_and_echo(root_id, text[len('тул+ '):])
    elif text.startswith('тул '):
        # «тул имя ключ=значение …» — запустить тул от имени корневой (стенд базовых тулов на процессах: тулу в чужом
        # процессе стартовать больше неоткуда — распознавателя у фикстуры нет).
        from kernel.entities.activity import ToolLaunchParams
        name, *pairs = text[len('тул '):].split()
        arguments = tuple(tuple(pair.split('=', 1)) for pair in pairs)
        ctx.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams(name, arguments))


async def _run_and_echo(root_id, command):
    """Запустить тул от имени корневой и, когда он умрёт, написать его ответ от имени корневой («ответ имя: …»)."""
    from kernel.entities.activity import ToolLaunchParams
    from kernel.events import FORM_SYNC
    ctx = state.CTX
    name, *pairs = command.split()
    arguments = tuple(tuple(pair.split('=', 1)) for pair in pairs)
    launched = []
    last = []

    def keep(payload):
        if launched and payload.activity_id == launched[0] and payload.last_message is not None:
            last.append(''.join(chunk.text for chunk in payload.last_message.chunks_non_atomic() if hasattr(chunk, 'text')))
        return None
    subscription = ctx.kernel_subscribe_atomic('before_kernel_delete_activity_atomic', keep, FORM_SYNC)
    try:
        launched.append(ctx.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams(name, arguments)))
        await ctx.kernel_wait_activity_gone_async(launched[0])
    finally:
        ctx.kernel_unsubscribe_atomic(subscription)
    ctx.kernel_add_message_atomic(root_id, Message((TextChunk(f'ответ {name}: {last[-1] if last else ""}'),),
                                                   author=root_id))


def register_tools(ctx):
    from kernel.tools import RoomAgentRootCreateParameters
    ctx.kernel_register_tool_atomic('stand_answer', stand_answer, DESCRIPTION, (_argument('text'),), default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_answer_fat', stand_answer_fat, DESCRIPTION, (_argument('size'),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('stand_hang', stand_hang, DESCRIPTION, (), default_timeout=0)
    # Волна уходит в другие миры — внешнее взаимодействие «да» (двери рассылки проверяют скоуп актов вызвавшего тула).
    ctx.kernel_register_tool_atomic('stand_wait_wave', stand_wait_wave, DESCRIPTION, (), default_timeout=0,
                                    external=True)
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
