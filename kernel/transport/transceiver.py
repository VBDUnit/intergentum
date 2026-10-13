# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмопередатчик (ТЗ 1.11б §2.2): отправить и принять сообщение или объект. Знает канал байт, протокол и
функцию «собеседник жив»; что за собеседник — не знает (процесс, собственный stdin, в будущем сокет).
Процессом не владеет и на него не ссылается: составную сущность «приёмопередатчик плюс дочерний процесс»
собирают комната (1.14) и пул (11в).

Внутри одна задача чтения: байты из канала → декодер протокола → две очереди слоя 006 (сообщения, объекты).
Ожидания — по Правилу 3: квант плюс `sanity` «не закрыт и собеседник жив»; единицы, уже лежащие в очереди,
отдаются и после смерти собеседника. Записи единиц в канал — под одним асинхронным замком (единица пишется
целиком, две отправки не перемешиваются). Конец потока — закрытие с причиной `eof`; ошибка протокола —
закрытие с причиной `protocol_error`, исключение всем ожидающим и последующим вызовам.

Модуль ядра не импортирует: ядро приходит объектом (для оповещений, настроек, двери задач); без ядра задача
ставится дверью слоя `sync/`, оповещений нет.
"""
import contextvars

from kernel.entities.message import Message
from kernel.transport.errors import (CLOSE_CLOSED, CLOSE_EOF, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR,
                                     TransportCapabilityError, TransportClosedError, TransportProtocolError)
from kernel.transport.protocol import KIND_ERROR, KIND_MESSAGE, TransportProtocol, describe_losses
from kernel.transport.channel import TransportChannel
from sync.async_floor import AsyncLock, AsyncQueue
from sync.base import validate_sanity
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle, spawn_task


def _severities():
    """Уровни оповещений — константы владельца; импорт ленивый: у стороны без ядра оповещений нет и ядро не грузится."""
    from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
    return SEVERITY_INFO, SEVERITY_WARNING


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
            from kernel.tasks import schedule_or_defer_kernel_task
            return schedule_or_defer_kernel_task(self._kernel, TaskHandle(task_name), self._read_loop, (),
                                                 context=contextvars.copy_context(),
                                                 reason=f'создании приёмопередатчика «{self._name}»')
        return spawn_task(self._read_loop, name=task_name)

    def _kernel_alive(self):
        return self._kernel is None or self._kernel.is_alive()

    async def _read_loop(self):
        decoder = self._protocol.decoder()
        try:
            while not self._closed and self._kernel_alive():
                data = await self._channel.pop_bytes_async()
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
            self._error = error
            self._notify(True, 'transport.protocol_error',
                         f'приёмопередатчик «{self._name}»: {error}; хвост {error.tail[:32].hex(" ")}')
            await self._close(CLOSE_PROTOCOL_ERROR)
        except TransportClosedError:
            await self._close(CLOSE_CLOSED)

    async def _dispatch(self, units):
        for unit in units:
            if unit.kind == KIND_ERROR:
                self._notify(True, 'transport.decode_diagnostic',
                             f'приёмопередатчик «{self._name}»: единица выброшена — {unit.value}')
                continue
            for diagnostic in unit.diagnostics:
                self._notify(True, 'transport.decode_diagnostic',
                             f'приёмопередатчик «{self._name}»: {diagnostic.text}')
            value = await unit.resolve_async()
            (self._messages if unit.kind == KIND_MESSAGE else self._objects).enqueue(value)

    def _notify(self, warning, code, text):
        kernel = self._kernel
        if kernel is not None and kernel.is_alive():
            info, warn = _severities()
            kernel.notifications.kernel_notify_atomic(warn if warning else info, code, text, source='transport')

    # --- отправка ---

    def _check_open(self):
        if self._error is not None:
            raise self._error
        if self._closed:
            raise TransportClosedError(self._close_reason or CLOSE_CLOSED,
                                       f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})')

    def _report_losses(self, message):
        losses = describe_losses(message, self.capabilities)
        if losses is not None:
            self._notify(False, 'transport.lossy_encoding', f'приёмопередатчик «{self._name}»: {losses}')

    async def _write(self, data):
        await self._write_lock.acquire(sanity=lambda: not self._closed, quantum=self._quantum)
        try:
            self._check_open()
            await self._channel.push_bytes_async(data)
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
            for hold in holds:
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
        return not self._closed and self._alive()

    async def _pop(self, queue):
        found, value = queue.try_dequeue()
        if found:
            return value
        if self._error is not None:
            raise self._error
        if self._closed:
            raise TransportClosedError(self._close_reason, f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})')
        try:
            return await queue.dequeue(self._pop_sanity, self._quantum)
        except WaitExhaustedError:
            found, value = queue.try_dequeue()
            if found:
                return value
            if self._error is not None:
                raise self._error from None
            if self._closed:
                raise TransportClosedError(self._close_reason,
                                           f'приёмопередатчик «{self._name}» закрыт ({self._close_reason})') from None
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
