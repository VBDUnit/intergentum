# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Трансляция мира (ТЗ gui §8; арх gui, справочный блок «Трансляция»; канон 090 §2, §7.2).

Один контекст захвата на исполнение `launch_gui`: зона — своя комната со вложенными, насквозь, тела не едут (шапка
едет). Создаётся при первой сессии, освобождается, когда потоков не осталось. Тикер `[stream].fps` раз в секунду реального
времени (пауза мира трансляцию не останавливает — канон 090 §7.2): P → кольцо и всем; вырожденный P → пульс всем мимо
кольца; P дать нельзя (базы нет) → I всем, кольцо очищено.

Снимок для новичка — пара «хвостовой P + I» (`capture_i_frame`): хвост — всем обычным кадром, I — только запросившему с
той же позицией; линия старых сессий непрерывна по построению. Все снятия одного контекста и запись в кольцо идут под
одним асинхронным замком слоя 006: укладка кадров асинхронна, и без замка кадры могли бы лечь в кольцо не в своём
порядке.

Позиция — сквозной номер записей кольца (кадры и общие уведомления). Сессия — объект сервера: переживает
переподключение потока; у каждого подключения своя очередь исходящих, отдача — задачей самого запроса потока, по
порядку. Медленный браузер (срок записи вышел, буфер соединения больше потолка) — поток рвётся, браузер переподключится
и догонит из кольца или возьмёт снимок."""
import collections
import weakref

from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, MessageId, RoomId, ToolActivityId
from kernel.notifications import SEVERITY_INFO
from kernel.snapshots import FRAME_I, CaptureSettings
from kernel.snapshots import records as frame_records
from sync.async_floor import AsyncLock, AsyncManualResetEvent, AsyncQueue
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue

from modules.gui.server import channel

#: Конец очереди исходящих подключения.
_STOP = None
#: Сколько знаков тел помнить, прежде чем вычистить умершие чанки.
BODIES_SWEEP = 4096

DROP_CLOSED = 'closed'
DROP_BACKPRESSURE = 'backpressure'
DROP_WRITE_TIMEOUT = 'write_timeout'
DROP_REPLACED = 'replaced'


#: Сколько последних итогов команд-тулов сессия помнит, чтобы повторить их переподключённому окну.
RESULTS_KEEP = 64


def _frame_message_chunks(records):
    """Адреса лент и бинарные ссылки берём из записей, которые действительно едут браузеру."""
    for record in records:
        label = record.label
        if label in (frame_records.LABEL_ACTIVITY, frame_records.LABEL_ACTIVITY_CREATED):
            activity = frame_records.activity_of(record) if label == frame_records.LABEL_ACTIVITY_CREATED else record
            feed = frame_records.activity_feed(activity)
            if feed is not None:
                for message in frame_records.feed_messages(feed):
                    yield activity.fields[1], message.fields[1], frame_records.message_chunks(message)
        elif label in (frame_records.LABEL_MESSAGE_ADDED, frame_records.LABEL_MESSAGE_INSERTED,
                       frame_records.LABEL_MESSAGE_CHANGED):
            message = frame_records.message_of(record)
            yield record.fields[1], message.fields[1], frame_records.message_chunks(message)
        elif label == frame_records.LABEL_MESSAGE_APPENDED:
            yield record.fields[1], record.fields[2], frame_records.appended_chunks(record)
        elif label == frame_records.LABEL_MESSAGE_TEXT_EXTENDED:
            yield record.fields[1], record.fields[2], frame_records.extended_chunks(record)


class Session:
    """Сессия браузера: id, пользователь; текущее подключение потока — своя очередь исходящих; последние итоги
    команд-тулов (номер запроса → блок уведомления) — повторяются окну при каждом подключении потока."""

    __slots__ = ('id', 'user', 'outbox', 'results', 'address')

    def __init__(self, session_id, user, address=None):
        self.id = session_id
        self.user = user
        #: Адрес клиента потока (последнего подключения): окно на этой машине или нет («Показать в проводнике»).
        self.address = address
        self.outbox = None
        self.results = ConcurrentDict(name=f'gui-results:{session_id}')


class Broadcaster:
    def __init__(self, ctx, room_id, settings, alive, on_tick=None):
        self._ctx = ctx
        #: Что ещё делать каждым тактом (ловля итогов вызовов — из потока тактов, не событиями).
        self._on_tick = on_tick
        self._room_id = room_id
        self._settings = settings
        self._alive = alive
        self._tick = 1.0 / settings.stream.fps
        self._ring = collections.deque(maxlen=settings.stream.ring_size)
        self._position = 0
        self._context = None
        self._lock = AsyncLock(name='gui-capture')
        self._stopped = AsyncManualResetEvent(name='gui-ticker-stop')
        #: Сессии: id → `Session`.
        self.sessions = ConcurrentDict(name='gui-sessions')
        #: Подключённые потоки: очередь исходящих → сессия.
        self._streams = ConcurrentDict(name='gui-streams')
        #: Знак тела → словарь слабых ссылок по ID чанка. Два имени могут ссылаться на одни байты.
        self.bodies = ConcurrentDict(name='gui-bodies')
        #: ID чанка → его собственная слабая ссылка, чтобы просмотрщик прочитал мету именно этого вложения.
        self.chunk_ids = ConcurrentDict(name='gui-chunk-ids')
        #: Общие уведомления из синхронного мира (обработчики событий модулей): уходят в кольцо ближайшим тактом.
        self._pending = ConcurrentQueue(name='gui-pending-notices')

    # --- позиция и кольцо ---

    @property
    def position(self):
        return self._position

    def _publish(self, block):
        """Запись кольца: позиция +1, в кольцо, всем потокам. Зовётся под замком снятий."""
        self._position += 1
        self._ring.append((self._position, block))
        for outbox in self._streams.keys_snapshot():
            outbox.enqueue(block)

    def _pulse(self, number):
        block = channel.pulse(number)
        for outbox in self._streams.keys_snapshot():
            outbox.enqueue(block)

    def _message_chunks(self, activity_id, message_id):
        try:
            activity = Identifier.parse(activity_id, expected=(AgentActivityId, ToolActivityId, RoomId))
            message = Identifier.parse(message_id, expected=(MessageId,))
            return self._ctx.kernel_get_message_atomic(activity, message).chunks_non_atomic()
        except (ActivityNotFoundError, MessageNotFoundError, IdentifierError):
            return ()

    def _index_frame_attachments(self, frame):
        deferred = {body.token: body.chunk for body in frame.bodies}
        tokens = {record.fields[1]: record.fields[2] for record in frame.records
                  if record.label == frame_records.LABEL_BODY and record.fields[2] in deferred}
        by_token = {}
        by_id = {}

        def remember(token, chunk):
            key = chunk.id.value
            ref = weakref.ref(chunk)
            by_id[key] = ref
            by_token.setdefault(token, {})[key] = ref

        for activity_id, message_id, chunks in _frame_message_chunks(frame.records):
            aliases = {}
            for record in chunks:
                if record.label != frame_records.LABEL_BINARY_CHUNK_BODY_REF:
                    continue
                key, number = record.fields[1], record.fields[5]
                if key in by_id or number not in tokens:
                    continue
                token = tokens[number]
                chunk = deferred[token]
                if chunk.id.value == key:
                    remember(token, chunk)
                else:
                    aliases[key] = token
            if aliases:
                for chunk in self._message_chunks(activity_id, message_id):
                    if isinstance(chunk, BinaryChunk) and chunk.identifier_generated:
                        token = str(chunk.body_token[1])
                        if aliases.get(chunk.id.value) == token:
                            remember(token, chunk)

        for token, refs in by_token.items():
            _, previous = self.bodies.try_get(token)
            if previous:
                refs.update((key, ref) for key, ref in previous.items() if key not in refs and ref() is not None)
        self.bodies.set_many(by_token.items())
        self.chunk_ids.set_many(by_id.items())

    def _remember_bodies(self, frame):
        """Обновление под замком захвата, до публикации кадра. Запросы только читают индексы."""
        if frame.bodies:
            self._index_frame_attachments(frame)
        sweep_chunks = self.chunk_ids.size() > BODIES_SWEEP
        if sweep_chunks or self.bodies.size() > BODIES_SWEEP:
            for token, refs in self.bodies.snapshot():
                live = {key: ref for key, ref in refs.items() if ref() is not None}
                if not live:
                    self.bodies.try_remove(token)
                elif len(live) != len(refs):
                    self.bodies.set(token, live)
        if sweep_chunks:
            for key, ref in self.chunk_ids.snapshot():
                if ref() is None:
                    self.chunk_ids.try_remove(key)

    def chunk_of(self, token):
        found, refs = self.bodies.try_get(token)
        if found:
            for ref in refs.values():
                chunk = ref()
                if chunk is not None:
                    return chunk
        return None

    def chunk_by_id(self, chunk_id):
        """Бинарный чанк из своих кадров по id или `None` (умер или в кадрах этого интерфейса не бывал)."""
        found, ref = self.chunk_ids.try_get(chunk_id) if isinstance(chunk_id, str) else (False, None)
        return ref() if found else None

    def queue_notice(self, kind, value):
        """Общее уведомление из синхронного кода (ждать замка снятий нельзя): ляжет в кольцо ближайшим тактом."""
        self._pending.enqueue((kind, value))

    def _drain_pending(self):
        capacity = False
        for kind, value in self._pending.drain():
            if kind == 'content_capacity':
                capacity = True
            else:
                self._publish(channel.notice(self._position + 1, kind, value))
        if capacity:
            self._publish(channel.notice(self._position + 1, 'content_capacity', None))

    async def publish_notice(self, kind, value):
        """Общее уведомление — через кольцо, всем."""
        async with self._lock.held(self._alive):
            self._publish(channel.notice(self._position + 1, kind, value))

    # --- контекст захвата ---

    def _ensure_context(self):
        if self._context is None:
            self._context = self._ctx.kernel_create_capture_context_atomic(CaptureSettings(
                rooms=(self._room_id,), through=True, bodies='skip', bodies_head=True, module_state=True,
                notifications=True))
        return self._context

    def _release_context(self):
        if self._context is not None:
            context, self._context = self._context, None
            self._ctx.kernel_release_capture_context_atomic(context)

    def _deliver(self, frame):
        """Кадр в линию: вырожденный — пульс; иначе запись кольца. Тела — в карту знаков; скоупы тел — закрыть."""
        try:
            if frame.is_degenerate:
                self._pulse(frame.number)
            else:
                if frame.kind == FRAME_I:
                    self._ring.clear()
                self._remember_bodies(frame)
                self._publish(channel.frame(self._position + 1, frame.bytes))
        finally:
            frame.release()

    async def tick(self):
        """Один такт: P (или вырожденный), а если базы нет — I; затем — работа такта сервера (итоги вызовов)."""
        try:
            await self._capture_tick()
        finally:
            if self._on_tick is not None:
                self._on_tick()

    async def _capture_tick(self):
        async with self._lock.held(self._alive):
            self._drain_pending()
            if self._streams.size() == 0:
                self._release_context()                 # потоков нет — кадры копить незачем
                return
            context = self._ensure_context()
            frame = await context.try_capture_p_frame_async()
            if frame is None:
                frame = await context.capture_frame_async()
            self._deliver(frame)

    async def snapshot(self):
        """Свежий I для новичка → блок `SNAPSHOT`; хвостовой P — всем (линия старых добита ровно до момента I)."""
        async with self._lock.held(self._alive):
            context = self._ensure_context()
            tail, main = await context.capture_i_frame_async()
            if tail is not None:
                self._deliver(tail)
            try:
                self._remember_bodies(main)
                return channel.snapshot(self._position, main.bytes)
            finally:
                main.release()

    async def run_ticker(self):
        """Тикер на реальных часах (срок внешней среды: браузер паузе мира не подчинён)."""
        while self._alive():
            if await self._stopped.try_wait_for(self._tick):
                return
            if self._alive():
                await self.tick()

    def shutdown(self):
        """Сервер гаснет: тикер стоп, потоки — конец очереди, контекст — освободить."""
        self._stopped.set()
        for outbox in self._streams.keys_snapshot():
            outbox.enqueue(_STOP)
        self._release_context()

    # --- подключение потока ---

    async def attach(self, session, since, first=None):
        """Подключить поток сессии → его очередь исходящих: `first` (личное `hello` новой сессии) — первым; докат из
        кольца с `since` либо `RESYNC`; дальше — живые записи (под тем же замком, что и запись в кольцо: щели нет)."""
        outbox = AsyncQueue(name=f'gui-stream:{session.id}')
        async with self._lock.held(self._alive):
            if first is not None:
                outbox.enqueue(first(self._position))
            if since is not None:
                oldest = self._ring[0][0] if self._ring else self._position + 1
                if since + 1 < oldest and since < self._position:
                    outbox.enqueue(channel.resync(self._position))
                else:
                    for position, block in self._ring:
                        if position > since:
                            outbox.enqueue(block)
            previous = session.outbox
            session.outbox = outbox
            if previous is not None:
                self._streams.try_remove(previous)
                previous.enqueue(_STOP)                   # то же окно переподключилось: прежний поток кончается
            self._streams.set(outbox, session)
        return outbox

    def has_streams(self):
        return self._streams.size() > 0

    def send_personal(self, session, block):
        """Личное уведомление сессии — в её текущий поток. Потока нет (обрыв, переподключение) — блок не доходит: всё
        личное, что окну нужно знать и после обрыва, повторяется при подключении (`replay_results`, ожидания и
        подмена мира — `GuiServer.connected`)."""
        outbox = session.outbox
        if outbox is not None:
            outbox.enqueue(block)

    def send_result(self, session, request_id, block):
        """Итог команды-тула: запомнить (окно могло быть без потока или блок ушёл в оборванный поток) и отправить.
        Окно берёт итог по номеру запроса один раз, повтор уже полученного игнорирует."""
        session.results.set(request_id, block)
        if session.results.size() > RESULTS_KEEP:
            keys = sorted(key for key, _ in session.results.snapshot())
            for key in keys[:len(keys) - RESULTS_KEEP]:
                session.results.try_remove(key)
        self.send_personal(session, block)

    def replay_results(self, session):
        """Подключение потока: повторить запомненные итоги по порядку запросов."""
        for _, block in sorted(session.results.snapshot(), key=lambda pair: pair[0]):
            self.send_personal(session, block)

    def detach(self, session, outbox):
        self._streams.try_remove(outbox)
        if session.outbox is outbox:
            session.outbox = None

    async def next_block(self, outbox):
        """Следующий блок потока или `None` — поток кончился (сервер гаснет, окно переподключилось)."""
        return await outbox.dequeue(self._alive)

    def notify_dropped(self, session, reason):
        self._ctx.kernel_notify_atomic(SEVERITY_INFO, 'gui.session_dropped', {'session': session.id, 'reason': reason,
                                                                             'user': session.user})
