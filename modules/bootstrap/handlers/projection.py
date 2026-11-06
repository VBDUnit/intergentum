# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция ленты корневой на канал процесса (записка `design_bootstrap_and_run.md` §3.3).

Механика — сущность ядра `FeedProjection`, полученная дверью контекста над захваченным каналом: очередь вывода,
писатель с обратным давлением, читатель, анти-эхо. Здесь — то, что у модуля своё:

- **Чья лента**: корневая активность главной комнаты процесса (ядро знает её само; канон MCP-сервера — «первая
  корневая комната всего процесса»).
- **Что уходит наружу**: то, что написала сама корневая (одно правило на всех уровнях: у дочернего процесса
  «stdout» — канал к родителю), — отправкой `send`, штатно «поставить в очередь вывода». Текстовому собеседнику
  (без второго уровня) ответ модели уходит целиком, когда дописан: по переходу `inference.token_receiving`
  true→false (реестр 120; решение владельца 05.11); пока флаг `true`, сообщение наружу не идёт.
- **Вход**: сообщение собеседника — доставкой `deliver`, штатно «в ленту корневой с автором `stdin`, тот же
  идентификатор» («добавить, если нет»: у ребёнка перекачка родителя дедупится по id).
- **Затенение** обеих сторон — публичной функцией `override_stdio_integration(send=, deliver=)`: затеняющий даёт пару
  «модуль, имя своей публичной функции» на сторону и получает затенённое как `base` — пульт (арх 060 «Пульты»:
  `base.send_atomic(message)` / `await base.deliver_async(message)`), жмёт его 0..n раз во время своего вызова, с
  прежним или изменённым сообщением (цепочка, как override при наследовании). Зовётся через ядро
  (`kernel_call_module_function_*`) — кадр затеняющего, виновник ошибки — он.
- **Второй уровень** (ТЗ 1.15и, пакет А): правки, удаления, вставки и пачечные замены ленты корневой — изменениями
  ленты ядра (`feed_changes` над `MESSAGE_CHANGED_EVENTS`) в ту же проекцию `offer_change`, тем же правилом автора
  (правка и вставка — только сообщений самой корневой; удаление — любого: у собеседника чужого нет — тишина); вход —
  дверью ядра `kernel_apply_feed_change_atomic` в ленту корневой, вставка — от `stdin`, как добавление. Своей механики
  нет: анти-эхо, порядок, потолок и схлопывание — у проекции.
- **Лента старта и финал тула** кладутся ядром без событий «добавлено» — их отдаёт сам модуль: ленту старта сразу
  после создания корневой (ровно столько сообщений, сколько положено при создании, — дублей с обработчиком нет по
  построению), финал — по событию «тул завершил исполнение».
"""
import dataclasses

from kernel.activities import FEED_EDITED, FEED_REMOVED, added_messages, feed_changes
from kernel.channels.projection import OVERFLOW_EVICT_OLDEST, OVERFLOW_REFUSE_NEW, OutboxPolicy, ProjectionReports
from kernel.entities.message import Message, ServiceAuthor
from kernel.modules import remote_control
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.bootstrap import schema, state

#: Флаг стрима ответа модели (реестр 120, писатель — инференс): `true` — дописывается, переход в `false` — дописан.
TOKEN_RECEIVING_KEY = 'inference.token_receiving'


def make_projection(ctx, settings):
    """Проекция над захваченным каналом по настройкам `[stdio]` — дверью ядра."""
    overflow = OVERFLOW_REFUSE_NEW if settings.stdio.overflow_policy == schema.REFUSE_NEW else OVERFLOW_EVICT_OLDEST
    return ctx.kernel_create_feed_projection_atomic(OutboxPolicy(settings.stdio.queue_size, overflow),
                                                    ProjectionReports(overflow=_overflowed, not_sent=_not_sent),
                                                    deliver=deliver_from_channel, on_input_end=_input_ended,
                                                    deliver_change=deliver_change_from_channel)


def _overflowed(limit, evicted):
    lost = 'старейшее сообщение потеряно' if evicted else 'новое сообщение не отправлено'
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.output_queue_overflow',
                                   f'очередь вывода ({limit}) полна: {lost}')


def _not_sent(message, error):
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.message_not_sent',
                                   f'сообщение {message.id.value} не уложилось в канал процесса — '
                                   f'{type(error).__name__}: {error}; вывод продолжается')


def projected_root():
    """Корневая активность главной комнаты процесса — чья лента идёт наружу; главной нет — `None`."""
    pair = _projected_pair()
    return pair[1] if pair is not None else None


def _projected_pair():
    """`(главная комната, её корневая)` или `None`: лента у них одна (арх 030 §1), в неё пишут по любому из двух id."""
    ctx = state.CTX
    main_room = ctx.kernel_get_main_room_atomic()
    if main_room is None or not ctx.kernel_activity_exists_atomic(main_room):
        return None
    return main_room, ctx.kernel_get_activity_atomic(main_room).root_id


# --- затенение отправки и доставки ---

@dataclasses.dataclass(frozen=True, slots=True)
class Shadow:
    """Затеняющая публичная функция: модуль, имя, класс (`send` — атомарно-быстрая, `deliver` — асинхронная)."""
    module: str
    name: str


@dataclasses.dataclass(frozen=True, slots=True)
class Override:
    """Одно затенение: номер (для снятия), модули, с выгрузкой которых оно снимается, стороны (`None` — не затенена)."""
    number: int
    owners: frozenset
    send: Shadow | None
    deliver: Shadow | None


def add_override(owners, send, deliver):
    """Поставить затенение поверх прежних; вернуть его номер (для снятия)."""
    number = state.OVERRIDE_NUMBERS.increment()
    entry = Override(number, frozenset(owners), send, deliver)
    while True:
        current = state.OVERRIDES.get()
        if state.OVERRIDES.compare_exchange(current, current + (entry,)) == current:
            return number


def remove_overrides(predicate):
    """Снять затенения, на которых `predicate(затенение)` истинно; вернуть, сколько снято."""
    while True:
        current = state.OVERRIDES.get()
        kept = tuple(entry for entry in current if not predicate(entry))
        if state.OVERRIDES.compare_exchange(current, kept) == current:
            return len(current) - len(kept)


@remote_control
class SendBase:
    """Пульт затенённой отправки (арх 060 «Пульты»): затеняющая `send(message, base)` жмёт `base.send_atomic(message)`
    0..n раз — во время своего вызова; после него пульт погашен ядром."""

    def __init__(self, inner):
        self._inner = inner

    def send_atomic(self, message):
        return self._inner(message)


@remote_control
class DeliverBase:
    """Пульт затенённой доставки: затеняющая `deliver(message, base)` ждёт `await base.deliver_async(message)` 0..n
    раз — во время своего вызова."""

    def __init__(self, inner):
        self._inner = inner

    async def deliver_async(self, message):
        return await self._inner(message)


def _base_send(message):
    """Штатная отправка: в очередь вывода проекции (потолок, анти-эхо — у неё)."""
    state.PROJECTION.offer(message)


def _send_chain():
    """Отправка с затенениями: каждое следующее получает предыдущее как `base`; зовёт ядро под замком — затеняющая
    функция атомарно-быстрая."""
    send = _base_send
    ctx = state.CTX
    for entry in state.OVERRIDES.get():
        if entry.send is not None:
            send = (lambda shadow, inner: lambda message: ctx.kernel_call_module_function_atomic(
                shadow.module, shadow.name, message, SendBase(inner)))(entry.send, send)
    return send


def _deliver_chain():
    """Доставка с затенениями (`None` — не затенена, штатная синхронная): асинхронная цепочка, `base` каждого —
    асинхронная функция предыдущего."""
    shadows = [entry.deliver for entry in state.OVERRIDES.get() if entry.deliver is not None]
    if not shadows:
        return None
    ctx = state.CTX

    async def base(message):
        return add_from_channel(message)
    deliver = base
    for shadow in shadows:
        async def layer(message, shadow=shadow, inner=deliver):
            return await ctx.kernel_call_module_function_async(shadow.module, shadow.name, message, DeliverBase(inner))
        deliver = layer
    return deliver


# --- выход ---

def _text_peer():
    """Собеседник без объектов (текстовый протокол): второго уровня (правок, вставок) у него нет."""
    channel = state.PROJECTION.channel
    return channel is not None and not channel.carries_objects


def _streaming(message):
    """Сообщение ещё дописывается инференсом: `inference.token_receiving = true` (реестр 120)."""
    return message.meta.find_visible(TOKEN_RECEIVING_KEY)[1] is True


def offer(message):
    """Сообщение ленты корневой — наружу, если его написала сама корневая: отправкой с затенениями. Текстовому
    собеседнику дописываемое сообщение не уходит — оно уйдёт целиком по переходу флага стрима (`on_meta_changed`)."""
    if state.PROJECTION is None or message.author is None or message.author != projected_root():
        return
    if _text_peer() and _streaming(message):
        return
    _send_chain()(message)


def on_meta_changed(payload):
    """Синхронный обработчик изменения меты сообщения: текстовому собеседнику ответ модели уходит одной строкой, когда
    он дописан, — по переходу `inference.token_receiving` true→false (гарантия М-5: последнее изменение сообщения;
    решение владельца 05.11). Ответ рождается пустой вставкой и растёт правками — второй уровень, которого у
    текстового собеседника нет; канал с объектами везёт их сам и сюда не попадает."""
    if state.PROJECTION is None or not _text_peer():
        return None
    if not any(change.name == TOKEN_RECEIVING_KEY and change.old is True and change.new is not True
               for change in payload.meta_changes):
        return None
    pair = _projected_pair()
    if pair is None or payload.activity_id not in pair:
        return None
    message = payload.message
    if message.author is not None and message.author == pair[1]:
        _send_chain()(message)
    return None


def on_feed_added(payload):
    """Синхронный обработчик добавления сообщения (одиночное и пачка — одинаково, в порядке операции): в ленту
    корневой главной комнаты — к решению."""
    if state.PROJECTION is None:
        return None
    pair = _projected_pair()
    if pair is None:
        return None
    for activity_id, message in added_messages(payload):
        if activity_id in pair:
            offer(message)
    return None


def on_feed_changed(payload):
    """Синхронный обработчик изменения ленты: изменения ленты корневой главной комнаты — наружу вторым уровнем по
    правилу автора; удаление — без проверки автора (у удалённого по пачке автора не узнать, а лишнее удаление у
    собеседника — тишина)."""
    if state.PROJECTION is None:
        return None
    pair = _projected_pair()
    if pair is None:
        return None
    root = pair[1]
    for activity_id, change in feed_changes(payload):
        if activity_id not in pair:
            continue
        if change.kind == FEED_REMOVED or change.message.author == root:
            state.PROJECTION.offer_change(change)
    return None


def on_tool_finished(payload):
    """Финал корневой-тула кладётся без событий «добавлено» (арх 020 §2 шаг 3): его берёт «завершила исполнение» —
    последнее сообщение ленты корневой; у исхода «void» финального сообщения нет."""
    from kernel.tools.model import OUTCOME_ERROR, OUTCOME_RESULT
    if state.PROJECTION is None or payload.outcome not in (OUTCOME_RESULT, OUTCOME_ERROR):
        return None
    if payload.activity_id != projected_root():
        return None
    ctx = state.CTX
    length = ctx.kernel_get_feed_length_atomic(payload.activity_id)
    if length:
        offer(ctx.kernel_get_message_at_atomic(payload.activity_id, length - 1))
    return None


def offer_start_feed(root_id, count):
    """Лента старта корневой — первые `count` сообщений, положенные ядром при создании без событий «добавлено»."""
    ctx = state.CTX
    for index in range(min(count, ctx.kernel_get_feed_length_atomic(root_id))):
        offer(ctx.kernel_get_message_at_atomic(root_id, index))


# --- вход ---

def _as_stdin(message):
    """Сообщение собеседника — от `stdin`; идентификатор сохраняется (у ребёнка-комнаты по нему дедупится перекачка)."""
    return Message(tuple(message.chunks_non_atomic()), author=ServiceAuthor.STDIN, identifier=message.id)


def deliver_from_channel(message):
    """Вход проекции (её флаг уже стоит): доставка с затенениями — без затенений штатная сразу, иначе асинхронная
    цепочка, которую проекция дождётся под своим флагом до следующего сообщения собеседника."""
    chain = _deliver_chain()
    if chain is None:
        return add_from_channel(message)
    return chain(message)


def add_from_channel(message):
    """Штатная доставка: сообщение собеседника — в ленту корневой, если она есть."""
    root = projected_root()
    if root is None or not state.CTX.kernel_activity_exists_atomic(root):
        return None
    return state.CTX.kernel_add_message_if_absent_atomic(root, _as_stdin(message))


def deliver_change_from_channel(change):
    """Вход второго уровня (флаг проекции уже стоит): изменение ленты собеседника — в ленту корневой дверью ядра;
    вставленное сообщение — от `stdin`, как добавленное (`_as_stdin`)."""
    root = projected_root()
    ctx = state.CTX
    if root is None or not ctx.kernel_activity_exists_atomic(root):
        return None
    if change.message is not None and change.kind != FEED_EDITED:
        change = dataclasses.replace(change, message=_as_stdin(change.message))
    return ctx.kernel_apply_feed_change_atomic(root, change)


def _input_ended():
    """Конец входа — реакция по настройкам `[eof]` задачей модуля (из читателя проекции ждать нельзя)."""
    from modules.bootstrap.handlers import lifecycle
    lifecycle.spawn(lifecycle.on_end_of_input_async, name='end_of_input')
