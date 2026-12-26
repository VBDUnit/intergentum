# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмопередатчик (ТЗ 1.11б §2.2): отправить и принять сообщение или объект. Знает канал байт, протокол и
функцию «собеседник жив»; что за собеседник — не знает (процесс, собственный stdin, в будущем сокет).
Процессом не владеет и на него не ссылается: составную сущность «приёмопередатчик плюс дочерний процесс»
собирают комната (1.14) и пул (11в).

Внутри одна задача чтения: байты из канала → декодер протокола → две очереди слоя 006 (сообщения, объекты).
Ожидания — по Правилу 3: квант плюс `sanity` «не закрыт и собеседник не объявлен мёртвым»; единицы, уже лежащие в
очереди, отдаются и после смерти собеседника. Смерть собеседника сама приём не закрывает (ТЗ 1.15и §2.2): пока поток
не дочитан, его последние слова в трубе — тоже его; «собеседник мёртв» — когда он мёртв, а задача чтения стоит в
ожидании байтов и не получает ни одного дольше `transport_peer_dead_grace` (трубу держит кто-то ещё, конца потока не
будет). Конец потока, пришедший раньше, — закрытие `eof` после выдачи всего прочитанного. Записи единиц в канал — под одним асинхронным замком (единица пишется
целиком, две отправки не перемешиваются). Конец потока — закрытие с причиной `eof`; ошибка протокола —
закрытие с причиной `protocol_error`, исключение всем ожидающим и последующим вызовам; любое иное падение
задачи чтения (ошибка канала, отозванный талон) — закрытие с причиной `reader_failed`, WARNING, ожидающим —
`TransportClosedError` в ближайший квант (арх 075 §2; ТЗ 1.15ж, пакет 1.4: мёртвый читатель не оставляет
ожидающих спать вечно). Единица, которую не удалось дочитать (чужой файл подменён между укладкой и приёмом,
тело не читается), выбрасывается с WARNING — приёмопередатчик жив, поток синхронен.

Модуль ядра не импортирует: ядро приходит объектом (для оповещений, настроек, двери задач); без ядра задача
ставится дверью слоя `sync/`, оповещений нет.
"""
import contextvars

from kernel.blocks.errors import BlockError
from kernel.entities.message import Message
from kernel.serialization.structural.registry import StructureError
from kernel.settings import TRANSPORT_SETTING_SPECS
from kernel.transport.errors import (CLOSE_CLOSED, CLOSE_EOF, CLOSE_OVERFLOW, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR,
                                     CLOSE_READER_FAILED,
                                     TransportCapabilityError, TransportClosedError, TransportProtocolError)
from kernel.transport.protocol import KIND_MESSAGE, TransportProtocol, describe_losses, screen_units
from kernel.transport.channel import TransportChannel
from sync.async_floor import AsyncLock, AsyncQueue
from sync.atomic import Atomic
from sync.base import validate_sanity
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.tasks import schedule_or_defer_kernel_task
from kernel.tasks import spawn_task_without_kernel
from kernel import system_acts
from sync.os_world import os_world


def _severities():
    """Уровни оповещений — константы владельца; импорт ленивый: у стороны без ядра оповещений нет и ядро не грузится."""
    return SEVERITY_INFO, SEVERITY_WARNING


#: Предел очереди принятых единиц у стороны без ядра — умолчание настройки `transport_receive_queue_units`.
RECEIVE_QUEUE_UNITS = TRANSPORT_SETTING_SPECS['transport_receive_queue_units'][0]
PEER_DEAD_GRACE = TRANSPORT_SETTING_SPECS['transport_peer_dead_grace'][0]


def _without_reader_frame(error):
    """Отказ, пойманный задачей чтения, — без её собственного кадра в голове трассы (находка гейта 1.16).

    Голова трассы пойманного исключения — кадр, где его поймали, то есть живая корутина чтения (после поимки она ещё
    закрывает приёмопередатчик). Отказ уходит вызывающим из других задач; их разбор трассы (`traceback.clear_frames`
    у `assertRaises` и подобных) очищал бы этот кадр, а очистка кадра приостановленной корутины её закрывает —
    посреди закрытия, в чужом контексте. Дальше по трассе — завершённые кадры места отказа, они остаются."""
    head = error.__traceback__
    return error.with_traceback(head.tb_next if head is not None else None)


class Transceiver:
    def __init__(self, channel, protocol, *, alive, kernel=None, quantum=None, name):
        if not isinstance(channel, TransportChannel):
            raise TypeError(f'канал — TransportChannel, получено {type(channel).__name__}')
        if not isinstance(protocol, TransportProtocol):
            raise TypeError(f'протокол — TransportProtocol, получено {type(protocol).__name__}')
        validate_sanity(alive)
        if not isinstance(name, str) or not name:
            raise TypeError('имя приёмопередатчика обязательно — по нему он виден в диагностике и именах задач')
        self._channel = channel
        self._protocol = protocol
        self._alive = alive
        self._kernel = kernel
        self._name = name
        if quantum is None and kernel is not None:
            quantum = kernel.settings.transport_wait_quantum
        self._quantum = quantum
        #: Предел каждой очереди принятых единиц; сторона без ядра — умолчание настройки (ТЗ 1.15ж, пакет 6.23).
        self._queue_limit = (kernel.settings.transport_receive_queue_units if kernel is not None
                             else RECEIVE_QUEUE_UNITS)
        #: Срок тишины после смерти собеседника и часы для него: у ядра — акт `sys.time.monotonic`, у стороны без ядра
        #: (воркер пула) — мир слоя на ОС, как у её примитивов.
        self._peer_dead_grace = kernel.settings.transport_peer_dead_grace if kernel is not None else PEER_DEAD_GRACE
        self._clock = system_acts.monotonic if kernel is not None else os_world().monotonic
        #: Ход задачи чтения: порций байт получено; стоит ли она сейчас в ожидании байтов; с какой порции и момента
        #: считается тишина при мёртвом собеседнике (`None` — отсчёта нет). Пишет читатель, читает предикат ожидания —
        #: оба в потоке цикла, но ячейки слоя: порядок «порция → ожидание» виден предикату как есть.
        self._reads = Atomic(0)
        self._reader_waiting = Atomic(0)
        self._quiet_since = None
        self._messages = AsyncQueue(f'transport.{name}.messages', quantum=quantum)
        self._objects = AsyncQueue(f'transport.{name}.objects', quantum=quantum)
        self._write_lock = AsyncLock(f'transport.{name}.write', quantum=quantum)
        self._closed = False
        self._close_reason = None
        self._error = None
        self._reader = self._spawn_reader()

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def protocol(self):
        return self._protocol

    @property
    def capabilities(self):
        return self._protocol.capabilities

    @property
    def channel(self):
        return self._channel

    @property
    def is_closed(self):
        return self._closed

    @property
    def close_reason(self):
        return self._close_reason

    # --- задача чтения ---

    def _spawn_reader(self):
        task_name = f'transport.{self._name}.reader'
        if self._kernel is not None:
            return schedule_or_defer_kernel_task(self._kernel, TaskHandle(task_name), self._read_loop, (),
                                                 context=contextvars.copy_context(),
                                                 reason=f'создании приёмопередатчика «{self._name}»')
        return spawn_task_without_kernel(self._read_loop, name=task_name)

    def _kernel_alive(self):
        return self._kernel is None or self._kernel.is_alive()

    async def _read_loop(self):
        decoder = self._protocol.decoder()
        try:
            while not self._closed and self._kernel_alive():
                self._reader_waiting.set(1)
                try:
                    data = await self._channel.pop_bytes_async()
                finally:
                    self._reader_waiting.set(0)
                if data:
                    self._reads.increment()
                if data is None:
                    await self._dispatch(decoder.finish())
                    self._notify(False, 'transport.closed_by_peer',
                                 f'приёмопередатчик «{self._name}»: собеседник закрыл поток')
                    await self._close(CLOSE_EOF)
                    return
                if not data:
                    continue
                await self._dispatch(decoder.feed(data))
        except TransportProtocolError as error:
            self._error = _without_reader_frame(error)
            self._notify(True, 'transport.protocol_error',
                         f'приёмопередатчик «{self._name}»: {error}; хвост {error.tail[:32].hex(" ")}')
            await self._close(CLOSE_PROTOCOL_ERROR)
        except TransportClosedError:
            await self._close(CLOSE_CLOSED)
        except Exception as error:               # задача чтения умерла не по протоколу: закрыть громко, не спать вечно
            await self._reader_failed(error)

    def _raise_error(self):
        # Каждому вызывающему — свой экземпляр отказа: подъём исключения дописывает к его трассе кадры поднявшего, и
        # общий объект склеивал бы трассы всех ждущих — разбор у одного (`traceback.clear_frames`) чистил бы живые
        # кадры другого. Трасса и причина — от хранимого отказа: в них только завершённые кадры.
        stored = self._error
        raise stored.again().with_traceback(stored.__traceback__) from stored.__cause__

    async def _reader_failed(self, error):
        self._error = TransportClosedError(CLOSE_READER_FAILED, f'приёмопередатчик «{self._name}»: задача чтения '
                                                                f'упала — {type(error).__name__}: {error}')
        self._error.__cause__ = _without_reader_frame(error)
        self._notify(True, 'transport.reader_failed', f'{self._error}; приёмопередатчик закрыт')
        await self._close(CLOSE_READER_FAILED)

    async def _dispatch(self, units):
        for unit in screen_units(units, dropped=self._unit_dropped, diagnosed=self._decode_diagnostic):
            try:
                value = await unit.resolve_async()
            except (StructureError, BlockError, OSError) as error:
                # Единица не дочиталась (тело по ссылке: файл подменён, не читается) — беда единицы, не потока:
                # блок прочитан целиком, следующая единица начинается с чистой границы.
                self._notify(True, 'transport.unit_dropped',
                             f'приёмопередатчик «{self._name}»: единица выброшена — {type(error).__name__}: {error}')
                continue
            queue = self._messages if unit.kind == KIND_MESSAGE else self._objects
            if queue.size() >= self._queue_limit:
                self._notify(True, 'transport.queue_overflow',
                             f'приёмопередатчик «{self._name}»: очередь принятых единиц достигла предела '
                             f'{self._queue_limit} (transport_receive_queue_units) — читатель не успевает; закрыт')
                await self._close(CLOSE_OVERFLOW)
                return
            queue.enqueue(value)

    def _unit_dropped(self, text):
        self._notify(True, 'transport.unit_dropped', f'приёмопередатчик «{self._name}»: единица выброшена — {text}')

    def _decode_diagnostic(self, text):
        self._notify(True, 'transport.decode_diagnostic', f'приёмопередатчик «{self._name}»: {text}')

    def _notify(self, warning, code, text):
        kernel = self._kernel
        if kernel is not None and kernel.is_alive():
            info, warn = _severities()
            kernel.notifications.kernel_notify_atomic(warn if warning else info, code, text, source='transport')

    # --- отправка ---

    def _check_open(self):
        if self._error is not None:
            self._raise_error()
        if self._closed:
            raise TransportClosedError(self._close_reason or CLOSE_CLOSED,
                                       f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})')

    def _report_losses(self, message):
        losses = describe_losses(message, self.capabilities)
        if losses is not None:
            self._notify(False, 'transport.lossy_encoding', f'приёмопередатчик «{self._name}»: {losses}')

    async def _write(self, data):
        try:
            await self._write_lock.acquire(sanity=lambda: not self._closed, quantum=self._quantum)
        except WaitExhaustedError:
            # Ожидание замка прервано закрытием: вызывающему — ошибка транспорта, не ошибка слоя `sync/`.
            raise TransportClosedError(self._close_reason or CLOSE_CLOSED,
                                       f'приёмопередатчик «{self._name}» закрыт во время ожидания записи '
                                       f'({self._close_reason or CLOSE_CLOSED})') from None
        try:
            self._check_open()
            await self._channel.push_bytes_async(data)
        except BrokenPipeError as error:
            # Собеседник закрыл сторону чтения. Его последние ответы ещё могут быть в пути.
            raise TransportClosedError(CLOSE_CLOSED, f'приёмопередатчик «{self._name}»: собеседник закрыл '
                                       'сторону чтения') from error
        finally:
            self._write_lock.release()

    async def _write_or_release(self, data, holds, before=None):
        """Записать единицу; не вышло (закрыт, собеседник умер) — скоупы тел закрыть здесь же: укладка состоялась,
        передача нет, держать файлы больше не для кого (ТЗ 1.15ж, пакет 1.3)."""
        try:
            if before is not None:
                before()
            await self._write(data)
        except BaseException:
            for hold in holds or ():
                hold.release()
            raise

    async def send_message_async(self, message):
        self._check_open()
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        data, holds = await self._protocol.encode_message_async(message)
        await self._write_or_release(data, holds, lambda: self._report_losses(message))
        return holds

    async def send_object_async(self, value):
        self._check_open()
        if not self.capabilities.encode_objects:
            raise TransportCapabilityError(f'приёмопередатчик «{self._name}»: протокол объектов не умеет')
        data, holds = await self._protocol.encode_object_async(value)
        await self._write_or_release(data, holds)
        return holds

    # --- приём ---

    def _pop_sanity(self):
        return not self._closed and not self._peer_declared_dead()

    def _peer_declared_dead(self):
        """Собеседник мёртв И задача чтения стоит в ожидании байтов без единой новой порции дольше срока тишины.
        Читатель занят (разбирает, достраивает единицу) или получил порцию — отсчёт тишины начинается заново: поток
        дочитывается сколько угодно долго, пока он идёт."""
        if self._alive():
            return False
        reads = self._reads.get()
        if not self._reader_waiting.get():
            self._quiet_since = None
            return False
        now = self._clock()
        since = self._quiet_since
        if since is None or since[0] != reads:
            self._quiet_since = (reads, now)
            return False
        return now - since[1] >= self._peer_dead_grace

    async def _pop(self, queue):
        found, value = queue.try_dequeue()
        if found:
            return value
        if self._error is not None:
            self._raise_error()
        if self._closed:
            raise TransportClosedError(self._close_reason, f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})')
        try:
            return await queue.dequeue(self._pop_sanity, self._quantum)
        except WaitExhaustedError:
            found, value = queue.try_dequeue()
            if found:
                return value
            if self._error is not None:
                self._raise_error()                               # контекст ожидания — шум; причина — своя
            if self._closed:
                raise TransportClosedError(self._close_reason,
                                           f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})') from None
            # Собеседник мёртв и поток дочитан (тишина дольше срока): приёмопередатчик закрывается с причиной, а не
            # только ошибка ожидающему (ТЗ 1.15ж, пакет 6.23; вердикт 3.6) — следующие операции видят закрытие.
            await self._close(CLOSE_PEER_DEAD)
            raise TransportClosedError(CLOSE_PEER_DEAD, f'приёмопередатчик «{self._name}»: собеседник мёртв') from None

    async def pop_message_async(self):
        return await self._pop(self._messages)

    async def pop_object_async(self):
        return await self._pop(self._objects)

    # --- закрытие ---

    async def _close(self, reason):
        if self._closed:
            return
        self._closed = True
        self._close_reason = reason
        await self._channel.close_async()

    async def close_async(self, reason=None):
        """Закрыть идемпотентно: задача чтения завершится по флагу, канал закрыт, ожидающие проснутся ошибкой."""
        await self._close(reason or CLOSE_CLOSED)

    def debug_snapshot(self):
        return {'name': self._name, 'closed': self._closed, 'reason': self._close_reason,
                'messages': self._messages.size(), 'objects': self._objects.size(),
                'protocol': type(self._protocol).__name__}
