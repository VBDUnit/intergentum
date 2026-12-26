# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Узел канала мира — `WorldChannel` (записка `design_process_rooms.md` §1; ТЗ 1.14 §1 п.1, 5–7).

Один класс на оба конца любого канала между мирами: канал вверх (собственные stdin/stdout процесса) и канал вниз
(пайпы дочернего мира). Два собственных потока и ни одной задачи цикла: читатель (порции → декодер протокола →
разбор единицы) и писатель (готовые байты → конечная точка); канал живёт, когда цикл событий заморожен.

Разбор единицы — единственное место, где решается «чьё это», и решается по признакам, которые подделать нельзя:
род единицы протокола (сообщение никогда не становится объектом) и закрытый перечень видов объектов
(`kernel/channels/kinds.py`). Ядерные объекты уходят ядру прямо в потоке читателя; владельческие — в очередь
владельца; сообщения — в очередь потребителя; незнакомое — оповещение и сброс. Отправить объект через сторону
потребителя нельзя: у неё есть только `send_message_async`; служебные объекты кладёт ядро (`enqueue_service`).

Тела между процессами одной машины (ТЗ 1.15е §2.9; вердикт В3): соседу на той же машине тело из собственного файла
не меньше порога уезжает ссылкой на файл, скоупы тел отправитель держит у менеджера каналов до запроса «тело
усыновлено» (`bodies.adopted`) или дедлайна. Единица со ссылкой на файл у получателя — «достраиваемая»: её, и всё
сообщения и владельческие объекты за ней, разбирает задача цикла в порядке прихода (цепочка `_chain`: пока она не
пуста, поток читателя кладёт туда и байтовые единицы — иначе сообщение байтами обогнало бы достраиваемое); ядерные
объекты (запросы, ответы, доклады) цепочку минуют — у отправителя они и так идут впереди сообщений.

«Закрыт» потребитель слышит только после финального опустошения (ТЗ 1.15ж, пакет 1.2): конец потока закрывает
канал, но достраиваемая единица и всё за ней ещё в цепочке, а последнее сообщение читатель кладёт в очередь за миг
до закрытия — поэтому `_pop` поднимает закрытие лишь при «закрыт И цепочка пуста и неактивна» (под тем же замком,
которым решается «в цепочку или напрямую») и только после ещё одной выборки, сделанной уже ПОСЛЕ этой проверки.
Причина закрытия — одна атомарная ячейка: признак и причина видны вместе, «закрыт (None)» не бывает. Достройка
одной единицы ограничена дедлайном удержания отправителя (`channel_body_hold_deadline`): дольше ждать нечего —
файла у владельца уже нет; единица выброшена с WARNING, цепочка идёт дальше.
"""
import asyncio

from kernel import system_acts
from kernel.acts.errors import TalonError
from kernel.blocks.errors import BlockError
from kernel.channels.broadcast import FAILED, HANDED
from kernel.channels.errors import ChannelOverflowError, NoRouteError
from kernel.atomic import detached_context
from kernel.activities.model import FeedChange
from kernel.channels.kinds import FEED_KINDS, KERNEL_KINDS, OWNER_KINDS
from kernel.channels.scopes import SCOPE_WORLD
from kernel.entities.identifiers import RoomId
from kernel.entities.message import Message
from kernel.serialization.structural import (BODY_FILE_REF, KernelUnpackContext, PackModes,
                                             RECIPIENT_PROCESS_WITH_KERNEL, StructureError)
from kernel.tasks import report_failed_task, schedule_or_defer_detached_kernel_task
from kernel.transport import (CLOSE_CLOSED, CLOSE_EOF, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR,
                              KIND_MESSAGE, KIND_OBJECT, NativeTransportProtocol, TextTransportProtocol, TransportClosedError,
                              TransportCapabilityError, TransportProtocolError)
from kernel.transport.protocol import describe_losses, screen_units
from sync.async_floor import AsyncAutoResetEvent
from sync.atomic import Atomic
from sync.base import deadline_sanity
from sync.collections_concurrent import ConcurrentQueue
from sync.errors import WaitExhaustedError
from sync.locks import Lock
from sync.mailbox import Mailbox
from sync.signals import AutoResetEvent
from sync.tasks import TaskHandle
from sync.threads import spawn_thread

PROTOCOL_NATIVE = 'native'
PROTOCOL_TEXT = 'text'
PROTOCOLS = (PROTOCOL_NATIVE, PROTOCOL_TEXT)
#: Режимы потребителя сообщений: копить (до захвата и у тел комнат), отдавать владельцу, отбрасывать (никто не взял).
MODE_BUFFER = 'buffer'
MODE_DISCARD = 'discard'
#: Причина закрытия: поток канала (читатель или писатель) упал не по протоколу — канал закрыт, чтобы не висеть молча.
CLOSE_THREAD_FAILED = 'thread_failed'
#: Запрос получателя отправителю «тела сообщения усыновлены» (ТЗ 1.15е §2.9): охват `world`, адресат — сосед по
#: каналу-источнику, `payload = {message: id сообщения}`; обработчик у отправителя отпускает скоупы, `result` — были ли.
BODIES_ADOPTED_REQUEST = 'bodies.adopted'
KEY_MESSAGE = 'message'
#: Ошибки достройки единицы, которые канал знает: тело не восстановилось, блок не родился, файл не прочитан — единица
#: выброшена с WARNING; прочее — баг, его докладывает ядро.
_RESOLVE_FAILURES = (StructureError, BlockError, OSError)
#: Судьба достраиваемой единицы (одна ячейка на единицу): ждём; готова — финал задачи успел первым; выброшена — ждущий
#: решил по дедлайну первым.
_UNIT_RESOLVING, _UNIT_RESOLVED, _UNIT_ABANDONED = 0, 1, 2


def make_protocol(kernel, kind, *, adopt_failed=None):
    """Протокол канала мира: нативный — тела байтами, а соседу на той же машине — ссылкой под удержанием (1.15е
    §2.9), получатель усыновляет такие тела копией (`adopt_failed(причина)` — куда доложить о неудаче; `None` —
    усыновления нет: кодировщик менеджера); текстовый — для человека и чужих программ, без объектов."""
    if kind == PROTOCOL_NATIVE:
        context = KernelUnpackContext(kernel, adopt_own_files=adopt_failed is not None, adopt_failed=adopt_failed)
        return NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                       unpack_context=context, kernel=kernel,
                                       max_unit_bytes=kernel.settings.transport_max_unit_bytes)
    if kind == PROTOCOL_TEXT:
        return TextTransportProtocol(unpack_context=KernelUnpackContext(kernel),
                                     max_line_bytes=kernel.settings.transport_max_unit_bytes)
    raise ValueError(f'протокол канала — один из {PROTOCOLS}, получено {kind!r}')


class WorldChannel:
    def __init__(self, manager, endpoint, protocol_kind, *, name, source, room_id=None, start=True):
        kernel = manager.kernel
        settings = kernel.settings
        self._manager = manager
        self._kernel = kernel
        self.endpoint = endpoint
        self.name = name
        # Комната, чьё тело на том конце (`RoomId`), — у канала процессной комнаты; у канала вверх и тестовых — `None`
        # (ТЗ 1.15ж, пакет 4.8: X-09 — тип вместо разбора текста источника).
        if room_id is not None and not isinstance(room_id, RoomId):
            raise TypeError(f'room_id канала — RoomId или None, получено {type(room_id).__name__}')
        self.room_id = room_id
        self.source = source
        self.protocol_kind = protocol_kind
        self.protocol = make_protocol(kernel, protocol_kind, adopt_failed=self._adopt_failed)
        #: Режимы укладки соседу на той же машине (1.15е §2.9): тело из собственного файла не меньше порога — ссылкой.
        self._file_ref_modes = PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body=BODY_FILE_REF,
                                         file_ref_threshold=settings.channel_body_file_ref_threshold,
                                         hold_until_adopted=True)
        #: Цепочка достраиваемых единиц и всего, что пришло за ними; `_chain_active` — задача цикла её разбирает.
        #: Замок — микросекунды из потока читателя и из цикла (решение «в цепочку или напрямую» неделимо с её опустошением).
        self._chain = ConcurrentQueue(f'channels.{name}.chain')
        self._chain_lock = Lock(f'channels.{name}.chain', floor_check=False)
        self._chain_active = False
        #: Слой запросов (ТЗ 1.15е §2.5): идентичность соседа по докладу о поддереве; сосед — процесс на этой машине
        #: (у канала вниз — из плана заказа при присоединении, у канала вверх — из доклада родителя; до него — байты).
        self.peer_identity = None
        self.same_machine = False
        self._quantum = settings.transport_wait_quantum
        self._owner_limit = settings.channel_owner_buffer_messages
        self._write_limit = settings.channel_write_queue_messages
        # Очереди потребителю: кладёт поток читателя или задача достройки, разбирает корутина владельца — ящик слоя
        # (ТЗ 1.15ж, пакет 4.11: X-24); цикл потребителя ящик приклеивает при первом ожидании.
        self._messages = Mailbox(f'channels.{name}.messages', loop=kernel.event_loop, quantum=self._quantum)
        self._owner_objects = Mailbox(f'channels.{name}.owner_objects', loop=kernel.event_loop, quantum=self._quantum)
        self._service = ConcurrentQueue(f'channels.{name}.service')
        self._outgoing = ConcurrentQueue(f'channels.{name}.outgoing')
        self._work = AutoResetEvent(f'channels.{name}.work', quantum=self._quantum)
        self._in_flight = Atomic(0)
        #: Писатель вышел (дописал при остановке, закрыт или собеседник ушёл): побудка ждущего дописывания.
        self._writer_exited = Atomic(0)
        self._writer_done = AsyncAutoResetEvent(f'channels.{name}.writer_done', quantum=self._quantum)
        #: Причина закрытия — одна ячейка: `None` — открыт; выставляется `compare_exchange(None, reason)` ровно раз.
        self._close_cause = Atomic(None)
        self._draining = Atomic(0)
        self._error = None
        #: Режим потребителя и счётчик сброшенного без потребителя — `Atomic` (ТЗ 1.15ж, пакет 2.4: CH-10): пишут поток
        #: читателя и цикл (`set_mode`); после постановки читатель перепроверяет режим — «проверил, потом положил» не
        #: оставляет сообщений в очереди режима discard.
        self._mode = Atomic(MODE_BUFFER)
        self._overflowing = False
        self._dropped_without_owner = Atomic(0)
        self._reader = self._writer = None
        if start:
            self.start_threads()

    def start_threads(self):
        """Потоки читателя и писателя. Канал мира рождается ДО замка ядра, потоки стартуют после присоединения
        (ТЗ 1.15ж, пакет 2.9: X-14, вердикт 2.4); контекст потоков — отсоединённый в любом случае: флаги замка или
        обработчика того, кто открыл канал, потокам не принадлежат (иначе их акты чтения и записи умирали бы на гейте
        З-10)."""
        if self._reader is not None:
            raise RuntimeError(f'канал «{self.name}»: потоки уже запущены')
        context = detached_context()
        name = self.name
        self._reader = context.run(spawn_thread, self._read_loop, sanity=self._wanted, name=f'channels.{name}.reader')
        self._writer = context.run(spawn_thread, self._write_loop, sanity=self._wanted, name=f'channels.{name}.writer')

    # --- состояние ---

    def _wanted(self):
        return self._close_cause.get() is None and self._kernel.is_alive()

    @property
    def is_closed(self):
        return self._close_cause.get() is not None

    @property
    def close_reason(self):
        return self._close_cause.get()

    def _drained_after_close(self):
        """Потребителю больше ничего не придёт: канал закрыт (или ядро умерло) и цепочка достройки пуста и неактивна.
        Проверка цепочки — под её замком: тем же, под которым `_dispatch` кладёт в неё, а `_resolve_chain_async`
        гасит активность, — иначе «пусто и неактивна» читалось бы посреди чужого решения."""
        if not self._kernel.is_alive():
            return True
        if not self.is_closed:
            return False
        with self._chain_lock.held(self._kernel.is_alive):
            return not self._chain_active and self._chain.size() == 0

    def messages_pending(self):
        return self._messages.size()

    def owner_objects_pending(self):
        return self._owner_objects.size()

    def writes_in_flight(self):
        return self._in_flight.get()

    def writes_pending(self):
        return self._service.size() + self._outgoing.size()

    @property
    def carries_objects(self):
        return self.protocol.capabilities.encode_objects

    # --- режим потребителя ---

    def set_mode(self, mode):
        """`buffer` — копить для потребителя; `discard` — никто не взял: накопленное сбросить, новое отбрасывать."""
        self._mode.set(mode)
        if mode == MODE_DISCARD:
            self._drop_buffered()

    def _drop_buffered(self):
        dropped = len(self._messages.drain())
        if dropped:
            self._dropped_without_owner.add(dropped)

    @property
    def dropped_without_owner(self):
        return self._dropped_without_owner.get()

    # --- чтение (поток) ---

    def _signal(self, event):
        loop = self._kernel.event_loop
        if loop is not None:
            event.set_from_thread(loop)

    def _read_loop(self):
        try:
            self._read_units()
        except Exception as error:                   # поток умер не по протоколу: канал закрыт громко, не навсегда открыт
            self._thread_failed('читатель', error)
        finally:
            self._release_side(self.endpoint.release_reader, 'читатель')

    def _write_loop(self):
        try:
            self._write_units()
        except Exception as error:
            self._thread_failed('писатель', error)
        finally:
            self._release_side(self.endpoint.release_writer, 'писатель')
            self._writer_exited.set(1)
            self._signal(self._writer_done)

    def _release_side(self, release, who):
        """Поток уходит — своя сторона точки отпускается им же (CH-11); отказ — громко, поток всё равно выходит."""
        try:
            release()
        except (TalonError, OSError) as error:
            self._manager.notify_warning('channels.release_failed',
                                         f'канал «{self.name}»: {who} не отпустил свою сторону — {type(error).__name__}: '
                                         f'{error}')

    def _thread_failed(self, who, error):
        self._error = error
        self._manager.notify_warning('channels.thread_failed',
                                     f'канал «{self.name}»: {who} упал — {type(error).__name__}: {error}; канал закрыт')
        self._close(CLOSE_THREAD_FAILED)

    def _read_units(self):
        decoder = self.protocol.decoder()
        while self._wanted():
            data = self.endpoint.read_step(self._quantum)
            if data is None:
                try:
                    self._dispatch(decoder.finish())
                except TransportProtocolError as error:
                    self._fail(error)
                    return
                self._manager.notify_info('channels.closed_by_peer', f'канал «{self.name}»: собеседник закрыл поток')
                self._close(CLOSE_EOF)
                return
            if not data:
                continue
            try:
                units = decoder.feed(data)
            except TransportProtocolError as error:
                self._fail(error)
                return
            self._dispatch(units)

    def _fail(self, error):
        self._error = error
        self._manager.notify_warning('channels.protocol_error',
                                     f'канал «{self.name}»: {error}; хвост {error.tail[:32].hex(" ")}')
        self._close(CLOSE_PROTOCOL_ERROR)

    def _dispatch(self, units):
        # Диагностики — не молча (ТЗ 1.15ж, пакет 3.5: CH-16): поток читателя докладывает дверью «из любого потока».
        for unit in screen_units(units, dropped=self._unit_dropped, diagnosed=self._decode_diagnostic):
            if not unit.is_pending and unit.kind == KIND_OBJECT and isinstance(unit.value, KERNEL_KINDS):
                self._deliver(unit)                     # ядерные объекты цепочку минуют (см. шапку модуля)
                continue
            start = False
            with self._chain_lock.held(self._kernel.is_alive):
                queued = self._chain_active or unit.is_pending
                if queued:
                    self._chain.enqueue(unit)
                    if not self._chain_active:
                        self._chain_active = True
                        start = True
            if start:
                schedule_or_defer_detached_kernel_task(self._kernel, TaskHandle(f'channels.{self.name}.resolve'),
                                              self._resolve_chain_async, (), reason='достраивании единицы канала')
            elif not queued:
                self._deliver(unit)

    def _unit_dropped(self, text):
        self._manager.notify_warning('channels.unknown_object', f'канал «{self.name}»: единица выброшена — {text}')

    def _decode_diagnostic(self, text):
        self._manager.notify_warning('channels.decode_diagnostic', f'канал «{self.name}»: {text}')

    def _deliver(self, unit):
        if unit.kind == KIND_MESSAGE or isinstance(unit.value, FEED_KINDS):
            self._accept_message(unit.value)        # изменение ленты — в ящик сообщений: порядок с ними один
        elif isinstance(unit.value, KERNEL_KINDS):
            self._manager.on_kernel_object(self, unit.value)
        elif isinstance(unit.value, OWNER_KINDS):
            self._owner_objects.post(unit.value)
        else:
            self._manager.notify_warning('channels.unknown_object',
                                         f'канал «{self.name}»: объект {type(unit.value).__name__} не из перечня '
                                         f'видов канала — выброшен')

    async def _resolve_chain_async(self):
        """Задача цикла: достроить единицы со ссылками на файлы (копия тела в свой своп) и отдать всё из цепочки в
        порядке прихода; усыновлённое сообщение — доложить отправителю запросом `bodies.adopted`. Цепочка опустела —
        разбудить ждущих потребителей: на закрытом канале именно это их финальный сигнал."""
        deadline = self._kernel.settings.channel_body_hold_deadline
        while True:
            with self._chain_lock.held(self._kernel.is_alive):
                found, unit = self._chain.try_dequeue()
                if not found:
                    self._chain_active = False
            if not found:
                self._messages.wake()
                self._owner_objects.wake()
                return
            if unit.is_pending:
                try:
                    resolved = await self._resolve_unit_async(unit, deadline)
                except _RESOLVE_FAILURES as error:
                    self._manager.notify_warning('channels.body_adopt_failed',
                                                 f'канал «{self.name}»: единица с телом по ссылке на файл не достроена '
                                                 f'и выброшена — {type(error).__name__}: {error}')
                    continue
                if not resolved:
                    continue
                self._deliver(unit)
                if unit.kind == KIND_MESSAGE:
                    await self._report_adopted_async(unit.value)
            else:
                self._deliver(unit)

    async def _resolve_unit_async(self, unit, deadline):
        """Достроить единицу задачей ядра и ждать её не дольше дедлайна удержания отправителя — квантами по Правилу 3
        (ТЗ 1.15и §2.1; вердикт (а) к вопросу 2: без отмены). Вернуть, достроена ли; ошибку достройки — поднять.

        Не дождались — единица выброшена с WARNING, а задача доживает сама и отпускает взятое (недостроенный блок
        убирает менеджер блоков); её поздний исход отбрасывается, поздняя ошибка — докладывается. Кто первым решил
        судьбу единицы — ждущий («выброшена») или финал задачи («готова»), — решает одна ячейка `compare_exchange`:
        исход на самой границе дедлайна не теряется и не докладывается дважды. Предикат актуальности ожидания — ядро
        живо, а не «канал открыт»: цепочка — финальное опустошение после конца потока (CH-01), и закрытие по EOF
        не выбрасывает последнюю единицу собеседника."""
        fate = Atomic(_UNIT_RESOLVING)

        def finished(handle):
            if fate.compare_exchange(_UNIT_RESOLVING, _UNIT_RESOLVED) == _UNIT_ABANDONED:
                self._late_resolution(handle, deadline)

        handle = TaskHandle(f'channels.{self.name}.resolve_unit', finished, handles_failure=True)
        schedule_or_defer_detached_kernel_task(self._kernel, handle, unit.resolve_async, (),
                                               reason='достраивании единицы канала')
        try:
            await handle.result_within_async(deadline, system_acts.monotonic, self._quantum,
                                             alive=self._kernel.is_alive)
            return True
        except WaitExhaustedError:
            if fate.compare_exchange(_UNIT_RESOLVING, _UNIT_ABANDONED) != _UNIT_RESOLVING:
                await handle.result_async(self._kernel.is_alive, self._quantum)   # готова на самой границе — берём
                return True
        if self._kernel.is_alive():
            self._manager.notify_warning('channels.body_adopt_failed',
                                         f'канал «{self.name}»: единица с телом по ссылке на файл не достроена за '
                                         f'дедлайн удержания отправителя {deadline} с и выброшена (настройка '
                                         f'channel_body_hold_deadline); достройка доживает и отпустит взятое сама')
        return False

    def _late_resolution(self, handle, deadline):
        """Финал достройки уже выброшенной единицы: удачный исход отбрасывается (её чанки уйдут со сборкой мусора,
        блоки — надгробиями менеджера блоков); знакомая ошибка достройки — WARNING, незнакомая — доклад ядра о
        задаче, упавшей без разбора: молча не умирает ни то, ни другое."""
        error = handle.error
        if error is None or isinstance(error, asyncio.CancelledError):
            return
        if isinstance(error, _RESOLVE_FAILURES):
            self._manager.notify_warning('channels.body_adopt_failed',
                                         f'канал «{self.name}»: достройка единицы, выброшенной по дедлайну {deadline} с, '
                                         f'завершилась после дедлайна ошибкой — {type(error).__name__}: {error}')
            return
        report_failed_task(self._kernel, handle)

    def _adopt_failed(self, reason):
        self._manager.notify_warning('channels.body_adopt_failed', f'канал «{self.name}»: {reason}')

    async def _report_adopted_async(self, message):
        target = self.peer_identity
        if target is None:
            self._manager.notify_warning('channels.body_adopt_failed',
                                         f'канал «{self.name}»: сосед не доложился — усыновление тел сообщения '
                                         f'{message.id.value} подтвердить некому, его скоупы отпустит дедлайн')
            return
        try:
            await self._manager.kernel_request_async(BODIES_ADOPTED_REQUEST, {KEY_MESSAGE: message.id.value},
                                                     scope=SCOPE_WORLD, target=target, reply=False)
        except (NoRouteError, TransportClosedError) as error:
            # Сосед ушёл раньше подтверждения (конец потока сразу за единицей — его последнее сообщение): его скоупы
            # отпустит его же дедлайн, а файл он держал до конца потока. На закрытом канале это штатно (INFO), на
            # открытом — сосед должен был быть достижим (WARNING).
            notify = self._manager.notify_info if self.is_closed else self._manager.notify_warning
            notify('channels.body_adopt_failed', f'канал «{self.name}»: усыновление тел сообщения {message.id.value} не '
                                                 f'подтверждено — {error}')

    def _accept_message(self, message):
        if self._mode.get() == MODE_DISCARD:
            self._dropped_without_owner.increment()
            return
        if self._messages.size() >= self._owner_limit:
            if not self._overflowing:
                self._overflowing = True
                self._manager.notify_warning(
                    'channels.owner_buffer_overflow',
                    f'канал «{self.name}»: потребитель не забирает сообщения — буфер {self._owner_limit} полон, новые '
                    f'сбрасываются до освобождения места (настройка channel_owner_buffer_messages)')
            return
        self._overflowing = False
        self._messages.post(message)
        if self._mode.get() == MODE_DISCARD:     # режим сменился между проверкой и постановкой: положенное — сбросить
            self._drop_buffered()

    # --- приём (цикл) ---

    def _closed_error(self):
        if self._error is not None:
            return self._error
        reason = self.close_reason or CLOSE_CLOSED
        return TransportClosedError(reason, f'канал «{self.name}» закрыт ({reason})')

    async def _pop(self, box):
        """Следующий элемент ящика; «закрыт» — только когда больше ничего не придёт, и только после выборки,
        сделанной ПОСЛЕ этой проверки: читатель кладёт последний элемент и закрывает канал в этом порядке, значит
        выборка после признака закрытия видит всё, что положено до него. Ждёт — квант за квантом, пока не пришло и
        не закрыто; смерть ядра — тоже «больше ничего не придёт» (её видит `_drained_after_close`)."""
        while True:
            found, item = box.try_take()
            if found:
                return item
            if self._drained_after_close():
                found, item = box.try_take()
                if found:
                    return item
                raise self._closed_error()
            try:
                await box.wait_async(lambda b: b.size() > 0 or self._drained_after_close(), self._kernel.is_alive,
                                     self._quantum)
            except WaitExhaustedError:
                continue                             # ядро умерло между квантами: следующий круг поднимет «закрыт»

    async def pop_message_async(self):
        """Следующее сообщение собеседника; принятое до конца потока отдаётся, затем — `TransportClosedError`.
        Изменение ленты (`FeedChange`), пришедшее потребителю, который читает только сообщения, — WARNING и мимо:
        его разбирает проекция ленты (`pop_feed_unit_async`)."""
        while True:
            item = await self._pop(self._messages)
            if not isinstance(item, FeedChange):
                return item
            self._manager.notify_warning('channels.unknown_object',
                                         f'канал «{self.name}»: изменение ленты «{item.kind}» сообщения '
                                         f'{item.message_id.value} у потребителя одних сообщений — выброшено')

    async def pop_feed_unit_async(self):
        """Следующая единица ленты собеседника в порядке прихода — сообщение или изменение ленты (`FeedChange`);
        принятое до конца потока отдаётся, затем — `TransportClosedError`."""
        return await self._pop(self._messages)

    async def pop_owner_object_async(self):
        """Следующий владельческий объект (`LaunchParams`, `Finish`)."""
        return await self._pop(self._owner_objects)

    # --- отправка ---

    async def send_message_async(self, message):
        """Уложить сообщение протоколом канала и поставить в очередь писателя; очередь полна — ошибка отправителю."""
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        if self.is_closed:
            raise self._closed_error()
        if self._outgoing.size() >= self._write_limit:
            self._manager.notify_warning('channels.write_queue_overflow',
                                         f'канал «{self.name}»: очередь записи {self._write_limit} сообщений полна — '
                                         f'собеседник не успевает читать')
            raise ChannelOverflowError(f'канал «{self.name}»: очередь записи полна ({self._write_limit} сообщений)')
        modes = self._file_ref_modes if self.same_machine and self.protocol_kind == PROTOCOL_NATIVE else None
        data, holds = await self.protocol.encode_message_async(message, modes)
        try:
            if self.is_closed:                       # закрылся, пока укладывали: держать файлы больше не для кого
                raise self._closed_error()
            losses = describe_losses(message, self.protocol.capabilities)
            if losses is not None:
                self._manager.notify_info('transport.lossy_encoding', f'канал «{self.name}»: {losses}')
            if holds:
                # До постановки в очередь: подтверждение получателя не должно застать скоупы незарегистрированными.
                self._manager.hold_bodies(message.id.value, holds, self)
        except BaseException:
            for hold in holds or ():
                hold.release()
            raise
        self._outgoing.enqueue(data)
        self._work.set()

    async def send_feed_change_async(self, change):
        """Уложить изменение ленты объектом протокола и поставить в очередь писателя вслед за сообщениями (порядок с
        ними один); тела — режимами протокола (байтами), без ссылок на файлы. Протокол без объектов —
        `TransportCapabilityError`; очередь полна — `ChannelOverflowError`, как у сообщений."""
        if not isinstance(change, FeedChange):
            raise TypeError(f'изменение ленты — FeedChange, получено {type(change).__name__}')
        if self.is_closed:
            raise self._closed_error()
        if not self.carries_objects:
            raise TransportCapabilityError(f'канал «{self.name}»: протокол {self.protocol_kind} объектов не везёт — '
                                           f'изменения ленты ему не отправить')
        if self._outgoing.size() >= self._write_limit:
            self._manager.notify_warning('channels.write_queue_overflow',
                                         f'канал «{self.name}»: очередь записи {self._write_limit} сообщений полна — '
                                         f'собеседник не успевает читать')
            raise ChannelOverflowError(f'канал «{self.name}»: очередь записи полна ({self._write_limit} сообщений)')
        data, holds = await self.protocol.encode_object_async(change)
        for hold in holds:                           # режимы протокола — байты: держать нечего (страховка)
            hold.release()
        if self.is_closed:
            raise self._closed_error()
        self._outgoing.enqueue(data)
        self._work.set()

    def enqueue_service(self, data, handle=None):
        """Служебная единица ядра (готовые байты): впереди сообщений; потеря недопустима — потолка нет. `handle` —
        ручка завершения волны (`BroadcastHandle`, приложение 06b §2.3): писатель отметит этот канал после записи
        или ошибки; закрытие канала отметит невыписанное «не удалось». `False` — канал закрыт, единица не принята."""
        if self.is_closed:
            return False
        self._service.enqueue((data, handle))
        self._work.set()
        return True

    def _next_unit(self):
        found, unit = self._service.try_dequeue()
        if found:
            return found, unit[0], unit[1]
        found, data = self._outgoing.try_dequeue()
        return found, data, None

    def _fail_pending_service(self, reason):
        """Отметить ручки всех служебных единиц, которые уже не будут записаны (канал закрыт): ждущий рассылки
        узнаёт исход сразу, а не по сроку."""
        for _data, handle in self._service.drain():
            if handle is not None:
                handle.mark(self.name, FAILED, reason)

    def _write_units(self):
        while True:
            if self.is_closed:                       # закрыт немедленно: неотправленное теряется (`close`)
                self._fail_pending_service(f'канал «{self.name}» закрыт')
                return
            found, data, handle = self._next_unit()
            if not found:
                if self.is_closed or not self._kernel.is_alive():
                    return
                if self._draining.get():
                    self._close(CLOSE_CLOSED)
                    return
                try:
                    self._work.wait(lambda: self._wanted() and not self._draining.get(), self._quantum)
                except WaitExhaustedError:
                    pass
                continue
            self._in_flight.set(1)
            try:
                self.endpoint.write_all(data)
            except (BrokenPipeError, OSError) as error:
                if handle is not None:
                    handle.mark(self.name, FAILED, f'запись не прошла — {error}')
                self._manager.notify_info('channels.closed_by_peer', f'канал «{self.name}»: запись не прошла — {error}')
                self._close(CLOSE_PEER_DEAD)
                return
            finally:
                self._in_flight.set(0)
            if handle is not None:
                handle.mark(self.name, HANDED)

    # --- закрытие ---

    def _close(self, reason):
        if self._close_cause.compare_exchange(None, reason) is not None:
            return
        self.endpoint.close()
        self._work.set()
        self._messages.wake()
        self._owner_objects.wake()
        self._fail_pending_service(f'канал «{self.name}» закрыт ({reason})')
        self._manager.channel_closed(self)

    def close(self, reason=CLOSE_CLOSED):
        """Закрыть немедленно (идемпотентно): неотправленное теряется, ожидающие просыпаются ошибкой."""
        self._close(reason)

    def close_write(self):
        """Закрыть сторону записи: собеседнику — конец потока (сирота у ребёнка), чтение продолжается."""
        self.endpoint.close_write()

    async def drain_and_close_async(self, timeout):
        """Дописать очередь не дольше `timeout` секунд и закрыть (остановка системы: последнее сообщение корневой
        комнаты ребёнка обязано дойти до родителя). Вернуть, успел ли писатель всё дописать."""
        self._draining.set(1)
        self._work.set()
        try:
            await self._writer_done.wait(deadline_sanity(timeout, system_acts.monotonic,
                                                         alive=lambda: self._writer_exited.get() == 0),
                                         self._quantum)
        except WaitExhaustedError:
            pass
        done = self._writer_exited.get() != 0 and self.writes_pending() == 0
        self._close(CLOSE_CLOSED)
        return done

    def threads(self):
        return self._reader, self._writer

    def debug_snapshot(self):
        return {'name': self.name, 'source': self.source, 'protocol': self.protocol_kind, 'closed': self.is_closed,
                'reason': self.close_reason, 'mode': self._mode.get(), 'messages': self._messages.size(),
                'owner_objects': self._owner_objects.size(), 'service': self._service.size(),
                'outgoing': self._outgoing.size(), 'in_flight': self._in_flight.get(),
                'chain': self._chain.size(), 'chain_active': self._chain_active,
                'peer_identity': self.peer_identity, 'same_machine': self.same_machine}
