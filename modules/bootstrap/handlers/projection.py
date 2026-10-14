# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция ленты корневой на канал процесса (записка `design_bootstrap_and_run.md` §3.3).

Механика — сущность ядра `FeedProjection`, полученная дверью контекста над захваченным каналом: очередь вывода,
писатель с обратным давлением, читатель, анти-эхо. Здесь — то, что у модуля своё:

- **Чья лента**: корневая активность главной комнаты процесса (ядро знает её само; канон MCP-сервера — «первая
  корневая комната всего процесса»).
- **Что уходит наружу**: решение «автор — сама корневая» (одно правило на всех уровнях: у дочернего процесса «stdout» —
  канал к родителю). Его можно затенить публичной функцией `override_stdio_integration`: затеняющий получает решение,
  которое затенил, и зовёт его, когда случай не его (цепочка, как override при наследовании).
- **Вход**: сообщение собеседника — в ленту корневой с автором `stdin`, тот же идентификатор («добавить, если нет»:
  у ребёнка перекачка родителя дедупится по id).
- **Лента старта и финал тула** кладутся ядром без событий «добавлено» — их отдаёт сам модуль: ленту старта сразу
  после создания корневой (ровно столько сообщений, сколько положено при создании, — дублей с обработчиком нет по
  построению), финал — по событию «тул завершил исполнение».
"""
from kernel.activities import added_messages
from kernel.channels.projection import OVERFLOW_EVICT_OLDEST, OVERFLOW_REFUSE_NEW, OutboxPolicy, ProjectionReports
from kernel.entities.message import Message, ServiceAuthor
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.bootstrap import schema, state


def make_projection(ctx, settings):
    """Проекция над захваченным каналом по настройкам `[stdio]` — дверью ядра."""
    overflow = OVERFLOW_REFUSE_NEW if settings.stdio.overflow_policy == schema.REFUSE_NEW else OVERFLOW_EVICT_OLDEST
    return ctx.kernel_create_feed_projection_atomic(OutboxPolicy(settings.stdio.queue_size, overflow),
                                                    ProjectionReports(overflow=_overflowed, not_sent=_not_sent),
                                                    deliver=add_from_channel, on_input_end=_input_ended)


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


# --- решение «уходит ли наружу» и его затенение ---

def _base_decision(message):
    """Решение модуля: наружу — то, что написала сама корневая."""
    return message.author is not None and message.author == projected_root()


def decision():
    """Решение с затенениями: каждое следующее затенение получает предыдущее как `base`."""
    decide = _base_decision
    for _number, _owner, override in state.OVERRIDES.get():
        decide = (lambda outer, inner: lambda message: outer(message, inner))(override, decide)
    return decide


def add_override(owner, decide):
    """Поставить затенение поверх прежних; вернуть его номер (для снятия)."""
    number = state.OVERRIDE_NUMBERS.increment()
    while True:
        current = state.OVERRIDES.get()
        if state.OVERRIDES.compare_exchange(current, current + ((number, owner, decide),)) == current:
            return number


def remove_overrides(predicate):
    """Снять затенения, на которых `predicate(номер, владелец)` истинно; вернуть, сколько снято."""
    while True:
        current = state.OVERRIDES.get()
        kept = tuple(entry for entry in current if not predicate(entry[0], entry[1]))
        if state.OVERRIDES.compare_exchange(current, kept) == current:
            return len(current) - len(kept)


# --- выход ---

def offer(message):
    """Сообщение ленты корневой — наружу, если так решено; очередь, потолок, анти-эхо — у проекции."""
    if state.PROJECTION is not None and decision()(message):
        state.PROJECTION.offer(message)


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


def resync_feed(root_id):
    """Сверка зеркала после горячей загрузки снимка: лента новой корневой — вверх целиком, мимо решения (у родителя
    зеркало дедупит по идентификаторам; это не вывод корневой, а замена мира, которую родитель сам заказал)."""
    ctx = state.CTX
    if state.PROJECTION is None:
        return
    for index in range(ctx.kernel_get_feed_length_atomic(root_id)):
        state.PROJECTION.offer(ctx.kernel_get_message_at_atomic(root_id, index))


# --- вход ---

def _as_stdin(message):
    """Сообщение собеседника — от `stdin`; идентификатор сохраняется (у ребёнка-комнаты по нему дедупится перекачка)."""
    return Message(tuple(message.chunks_non_atomic()), author=ServiceAuthor.STDIN, identifier=message.id)


def add_from_channel(message):
    """Вход проекции (её флаг уже стоит): сообщение собеседника — в ленту корневой, если она есть."""
    root = projected_root()
    if root is None or not state.CTX.kernel_activity_exists_atomic(root):
        return None
    return state.CTX.kernel_add_message_if_absent_atomic(root, _as_stdin(message))


def _input_ended():
    """Конец входа — реакция по настройкам `[eof]` задачей модуля (из читателя проекции ждать нельзя)."""
    from modules.bootstrap.handlers import lifecycle
    lifecycle.spawn(lifecycle.on_end_of_input_async, name='end_of_input')
