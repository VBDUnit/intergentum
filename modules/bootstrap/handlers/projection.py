# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция корневой ленты на канал процесса (бутстрап §16 и справочный блок «Проекция»).

Вход — задача-читатель: сообщение собеседника → лента корневой с автором `stdin` (у ребёнка-комнаты — с тем же
идентификатором, «добавить, если нет»: перекачка родителя дедупится по id). Выход — синхронный обработчик добавления
в ленту корневой кладёт ССЫЛКУ на сообщение в очередь (атомарно, без кодирования под замком), задача-писатель
укладывает его протоколом канала. Наружу не идёт: положенное самой проекцией входа (анти-эхо по построению) и любое
сообщение с автором `stdin`. Владельческие объекты канала — отдельная задача: `finish` — снос корневой.
Конец входа: метка `bootstrap.keep_alive` у корневой — читатель гаснет, комната живёт; нет метки — снос корневой.
"""
from kernel.activities import added_messages
from kernel.entities.message import Message, ServiceAuthor
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.bootstrap import schema, state

#: Метка у корневой активности, по которой конец входа не сносит комнату (бутстрап §15; область — глобальная).
KEEP_ALIVE = 'bootstrap.keep_alive'


def _is_root_feed(activity_id):
    return activity_id is not None and activity_id in (state.ROOM_ID, state.ROOT_ID)


# --- выход ---

def on_root_feed_added(payload):
    """Синхронный обработчик добавления сообщения: в ленту корневой — в очередь вывода (и всё); одиночное добавление
    и пачка — одинаково, в порядке операции."""
    if state.PUMPING.get():
        return None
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
    if message.author is ServiceAuthor.STDIN:
        return
    if state.STARTUP and not state.OFFERED.add(message.id):
        return                                      # уже отправил досмотр ленты старта (или обработчик — его)
    limit = state.SETTINGS.stdio.queue_size
    evict = state.SETTINGS.stdio.overflow_policy != schema.REFUSE_NEW
    # Проверка потолка и добавление — одной операцией очереди (B-06): `offer` зовут и из обработчика под замком, и из
    # задачи цикла без замка — порознь вышло бы «две старых выброшено при одной лишней» или очередь сверх потолка.
    accepted, evicted = state.OUTBOX.enqueue_bounded(message, limit, evict_oldest=evict)
    if not accepted:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.output_queue_overflow',
                                       f'очередь вывода ({limit}) полна: новое сообщение не отправлено')
        return
    if evicted is not None:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'bootstrap.output_queue_overflow',
                                       f'очередь вывода ({limit}) полна: старейшее сообщение потеряно')
    if state.LOOP is not None:
        state.OUTBOX_SIGNAL.set_from_thread(state.LOOP)


#: Пауза писателя при полной очереди записи канала (обратное давление): квант, после которого сообщение — снова.
OVERFLOW_PAUSE = 0.05


async def flush():
    """Записать всё накопленное в канал (по сообщению; запись целиком — строкочитатели ждут строку немедленно).
    Очередь записи канала полна — сообщение не теряется и писатель не падает: пауза и повтор того же сообщения
    (ТЗ 1.15ж, пакет 3.1: B-01 — иначе вывод вставал навсегда)."""
    from kernel.channels.errors import ChannelOverflowError
    from kernel.transport import TransportClosedError
    while True:
        found, message = state.OUTBOX.try_dequeue()
        if not found:
            return
        while True:
            try:
                await state.HANDLE.send_message_async(message)
                break
            except ChannelOverflowError:
                if state.HANDLE.is_closed:
                    return
                await state.OUTBOX_SIGNAL.try_wait_for(OVERFLOW_PAUSE)
            except TransportClosedError:
                return                              # собеседник ушёл: писать некуда, конец входа решит судьбу


async def writer():
    """Единственный, кто пишет в канал: по очереди, целиком. Живёт до стадии подготовки к выгрузке модуля
    (`lifecycle.prepare_unload_async`): по её знаку выписывает всё накопленное и выходит, стадия его ждёт (иначе
    сообщение «в полёте» у писателя потерялось бы при гашении канала). Остановка процесса сама по себе писателя не
    гасит: пока умирают чужие модули, их финальные сообщения в корневой ленте ещё уходят наружу."""
    from sync.errors import WaitExhaustedError
    while not state.HANDLE.is_closed:
        await flush()
        if state.FINISHING.get() and state.OUTBOX.size() == 0:
            return
        try:
            await state.OUTBOX_SIGNAL.wait(lambda: not state.HANDLE.is_closed and not state.FINISHING.get()
                                           and state.OUTBOX.size() == 0)
        except WaitExhaustedError:
            continue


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
    token = state.PUMPING.set(True)
    try:
        return state.CTX.kernel_add_message_if_absent_atomic(state.ROOT_ID, _as_stdin(message))
    finally:
        state.PUMPING.reset(token)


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


async def reader():
    from kernel.transport import TransportClosedError, TransportProtocolError
    while True:
        try:
            message = await state.HANDLE.pop_message_async()
        except (TransportClosedError, TransportProtocolError):
            if not _keep_alive():
                delete_root_room()                  # поведение unix-фильтра; у ребёнка — самоликвидация сироты
            return
        if state.ROOT_ID is not None and state.CTX.kernel_activity_exists_atomic(state.ROOT_ID):
            add_from_channel(message)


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
