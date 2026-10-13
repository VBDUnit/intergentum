# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция корневой ленты на канал процесса (бутстрап §16 и справочный блок «Проекция»).

Механика проекции — сущность ядра `FeedProjection` (ТЗ 1.15ж, пакет 4.12; вердикт 2.2: одна на тело удалённой
комнаты и на модуль старта): очередь вывода по политике `[stdio]`, задача-писатель с обратным давлением,
задача-читатель, анти-эхо по построению (положенное входом проекции наружу не возвращается). Здесь — то, что у
модуля своё: какая лента (корневая), вход — с автором `stdin` (у ребёнка-комнаты — с тем же идентификатором, «добавить,
если нет»: перекачка родителя дедупится по id), наружу не идёт сообщение с автором `stdin`, досмотр ленты старта,
финал корневой-тула, владельческие объекты канала (`finish` — снос корневой, `apply_snapshot` — горячая загрузка),
конец входа: метка `bootstrap.keep_alive` у корневой — читатель гаснет, комната живёт; нет метки — снос корневой.
"""
from kernel.activities import added_messages
from kernel.channels.projection import (OVERFLOW_EVICT_OLDEST, OVERFLOW_REFUSE_NEW, FeedProjection, OutboxPolicy,
                                        ProjectionReports)
from kernel.entities.message import Message, ServiceAuthor
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.bootstrap import schema, state

#: Метка у корневой активности, по которой конец входа не сносит комнату (бутстрап §15; область — глобальная).
KEEP_ALIVE = 'bootstrap.keep_alive'
#: Квант писателя: пауза при полной очереди записи канала (обратное давление) и шаг ожидания очереди вывода.
QUANTUM = 0.05


def make_projection(ctx, handle, settings):
    """Проекция над захваченным каналом процесса по настройкам `[stdio]`."""
    overflow = OVERFLOW_REFUSE_NEW if settings.stdio.overflow_policy == schema.REFUSE_NEW else OVERFLOW_EVICT_OLDEST
    return FeedProjection('bootstrap.stdio', policy=OutboxPolicy(settings.stdio.queue_size, overflow),
                          reports=ProjectionReports(overflow=_overflowed, not_sent=_not_sent),
                          alive=lambda: ctx.is_alive, quantum=QUANTUM, deliver=add_from_channel,
                          on_input_end=_input_ended, channel=handle)


def _overflowed(limit, evicted):
    lost = 'старейшее сообщение потеряно' if evicted else 'новое сообщение не отправлено'
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.output_queue_overflow',
                                   f'очередь вывода ({limit}) полна: {lost}')


def _not_sent(message, error):
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.message_not_sent',
                                   f'сообщение {message.id.value} не уложилось в канал процесса — '
                                   f'{type(error).__name__}: {error}; вывод продолжается')


def _is_root_feed(activity_id):
    return activity_id is not None and activity_id in (state.ROOM_ID, state.ROOT_ID)


# --- выход ---

def on_root_feed_added(payload):
    """Синхронный обработчик добавления сообщения: в ленту корневой — в очередь вывода (и всё); одиночное добавление
    и пачка — одинаково, в порядке операции."""
    for activity_id, message in added_messages(payload):
        if _is_root_feed(activity_id):
            offer(message)
    return None


def on_root_tool_finished(payload):
    """Финал корневой-тула кладётся без событий «добавлено» (арх 020 §2 шаг 3): его берёт «завершила исполнение» —
    последнее сообщение ленты корневой; у исхода «void» финального сообщения нет."""
    from kernel.tools.model import OUTCOME_ERROR, OUTCOME_RESULT
    if payload.activity_id != state.ROOT_ID or payload.outcome not in (OUTCOME_RESULT, OUTCOME_ERROR):
        return None
    ctx = state.CTX
    length = ctx.kernel_get_feed_length_atomic(state.ROOT_ID)
    if length:
        offer(ctx.kernel_get_message_at_atomic(state.ROOT_ID, length - 1))
    return None


def offer(message):
    """Сообщение корневой ленты — наружу: кроме автора `stdin` и уже отправленного досмотром старта; очередь, потолок,
    анти-эхо — у проекции."""
    if message.author is ServiceAuthor.STDIN or state.PROJECTION is None:
        return
    if state.STARTUP and not state.OFFERED.add(message.id):
        return                                      # уже отправил досмотр ленты старта (или обработчик — его)
    state.PROJECTION.offer(message)


def offer_startup_feed():
    """Досмотр ленты корневой сразу после создания: сообщения старта (задача агента, хвост argv) легли в ленту до того,
    как обработчик узнал идентификаторы корневой. Дубли с обработчиком исключает отметка id «кто первым»."""
    ctx = state.CTX
    for index in range(ctx.kernel_get_feed_length_atomic(state.ROOT_ID)):
        offer(ctx.kernel_get_message_at_atomic(state.ROOT_ID, index))
    state.STARTUP = False
    state.OFFERED.clear()


# --- вход ---

def _as_stdin(message):
    """Сообщение собеседника — от `stdin`; идентификатор сохраняется (у ребёнка-комнаты по нему дедупится перекачка)."""
    return Message(tuple(message.chunks_non_atomic()), author=ServiceAuthor.STDIN, identifier=message.id)


def add_from_channel(message):
    """Вход проекции (её флаг уже стоит): сообщение собеседника — в ленту корневой, если корневая жива."""
    if state.ROOT_ID is None or not state.CTX.kernel_activity_exists_atomic(state.ROOT_ID):
        return None
    return state.CTX.kernel_add_message_if_absent_atomic(state.ROOT_ID, _as_stdin(message))


def delete_root_room():
    ctx = state.CTX
    if state.ROOM_ID is not None and ctx.kernel_activity_exists_atomic(state.ROOM_ID):
        ctx.kernel_delete_room_long_atomic(state.ROOM_ID)


def _keep_alive():
    from kernel.entities.meta import AREA_GLOBAL
    ctx = state.CTX
    if state.ROOT_ID is None or not ctx.kernel_activity_exists_atomic(state.ROOT_ID):
        return False
    found, value = ctx.kernel_get_activity_meta_atomic(state.ROOT_ID).try_get(AREA_GLOBAL, KEEP_ALIVE)
    return found and value is True


def _input_ended():
    """Конец входа: метки `keep_alive` нет — снос корневой (поведение unix-фильтра; у ребёнка — самоликвидация сироты)."""
    if not _keep_alive():
        delete_root_room()


async def owner_objects():
    from kernel.channels.kinds import ApplySnapshot, Finish
    from kernel.transport import TransportClosedError, TransportProtocolError
    while True:
        try:
            item = await state.HANDLE.pop_owner_object_async()
        except (TransportClosedError, TransportProtocolError):
            return
        if isinstance(item, Finish):
            delete_root_room()
            return
        if isinstance(item, ApplySnapshot):
            await apply_snapshot(item)


async def apply_snapshot(snapshot):
    """Горячая загрузка от родителя (1.15д; записка снимков §9.4): мир замещается снимком, корневая — корневая комната
    восстановленного мира; прежняя корневая снесена предочисткой — процесс при этом не останавливается. Отказ —
    ERROR `bootstrap.apply_snapshot_failed`, мир живёт как жил (фаза 1 ничего не трогает). Лента новой корневой —
    вверх целиком: у родителя зеркало дедупит по идентификаторам."""
    from kernel.snapshots import SnapshotLoadError
    from modules.bootstrap.handlers import lifecycle
    ctx = state.CTX
    state.REPLACING_ROOT = True
    try:
        await lifecycle.load_world_from_parent(snapshot, None)
    except (SnapshotLoadError, schema.RootStartError) as error:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'bootstrap.apply_snapshot_failed',
                                 f'снимок от родителя не применён: {type(error).__name__}: {error}')
        return
    finally:
        state.REPLACING_ROOT = False
    if state.ROOT_ID is not None and ctx.kernel_activity_exists_atomic(state.ROOT_ID):
        for index in range(ctx.kernel_get_feed_length_atomic(state.ROOT_ID)):
            offer(ctx.kernel_get_message_at_atomic(state.ROOT_ID, index))
