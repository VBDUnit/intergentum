# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов канала процесса и рассылки (ТЗ 1.14 §4; записка `design_process_rooms.md`).

Ядро «в одиночестве» со всеми подсистемами. Канал вверх и каналы миров в contract-тестах — над парой конечных точек
в памяти (`memory_endpoint_pair`): что одна сторона записала, другая читает порциями; потоки канала ядра работают с
ней так же, как с актами `stdio.*_sync` над пайпами. Собеседник ядра — `Peer`: он кодирует и декодирует единицы тем же
нативным протоколом 075, каким пользуется ядро, и видит каждую единицу отдельно (по ней проверяется разделение
потоков). Настоящие процессы — в стенде `tests/stand/process_rooms/`.
"""
import os
import sys

from kernel.channels import PROTOCOL_NATIVE, PROTOCOL_TEXT, ChannelEndpoint, UplinkSpec
from kernel.channels.kinds import Finish, LaunchParams, Wave
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.kernel import Kernel
from kernel.serialization.structural import KernelUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL
from kernel.transport import KIND_ERROR, KIND_MESSAGE, KIND_OBJECT, NativeTransportProtocol, TextTransportProtocol
from sync.collections_concurrent import ConcurrentQueue
from sync.errors import WaitExhaustedError
from sync.signals import AutoResetEvent
from tests.base import ROOT
from tests.contract.kernel.data_units._support import HEADER, PERIOD, THRESHOLD, as_module
from tests.contract.kernel.kernel_lock_and_context._support import settings
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase, ToolsContractCase, TICK
from tests.contract.sync._support import DEADLINE, wait_until

__all__ = ('PROTOCOL_NATIVE', 'PROTOCOL_TEXT', 'Finish', 'LaunchParams', 'Wave', 'DEADLINE', 'wait_until',
           'wait_until_async',
           'as_module', 'memory_endpoint_pair', 'MemoryEndpoint', 'Peer', 'text', 'ChannelsContractCase',
           'ChannelsAsyncContractCase', 'set_dir', 'module_state', 'SETS_DIR')

#: Шаг ожидания конечной точки в памяти: малый, чтобы потоки канала просыпались быстро.
STEP = 0.01
#: Наборы модулей-фикстур этого захода.
SETS_DIR = os.path.join(ROOT, 'tests', '_dummies', 'process_rooms')


async def wait_until_async(predicate, seconds=DEADLINE):
    """`wait_until` для асинхронного теста: шаг — `asyncio.sleep`, цикл событий живёт (сток, таймеры)."""
    import asyncio
    import time
    stop = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= stop:
            return False
        await asyncio.sleep(STEP)
    return True


def set_dir(name):
    path = os.path.join(SETS_DIR, name)
    if not os.path.isdir(path):
        raise FileNotFoundError(f'набора фикстур {name} нет: {path}')
    return path


def module_state(name):
    """Модуль `state` фикстуры (`modules.<имя>.state`), уже импортированный её `init`."""
    return sys.modules[f'modules.{name}.state']


def text(*parts, author=None, identifier=None):
    return Message(tuple(TextChunk(part) for part in parts), author=author, identifier=identifier)


class MemoryEndpoint(ChannelEndpoint):
    """Одна сторона пары в памяти, потокобезопасная: запись кладёт порцию собеседнику, чтение ждёт до таймаута."""

    def __init__(self, name):
        self.name = name
        self._inbox = ConcurrentQueue(f'memory_endpoint.{name}')
        self._signal = AutoResetEvent(f'memory_endpoint.{name}')
        self._peer = None
        self._closed = False
        self._peer_closed = False
        #: Каждая запись — отдельной порцией: по журналу видно, что единицы не перемешались и в каком порядке шли.
        self.written = ConcurrentQueue(f'memory_endpoint.{name}.written')
        #: Пока ложь — запись ждёт (тест приоритета писателя держит канал «занятым»).
        self.write_gate = True

    def read_step(self, timeout):
        found, data = self._inbox.try_dequeue()
        if found:
            return data
        if self._closed or self._peer_closed:
            return None
        import time
        stop = time.monotonic() + timeout
        try:
            self._signal.wait(lambda: time.monotonic() < stop and not self._closed and not self._peer_closed, STEP)
        except WaitExhaustedError:
            pass
        found, data = self._inbox.try_dequeue()
        if found:
            return data
        return None if (self._closed or self._peer_closed) else b''

    def try_read(self):
        """Без ожидания (поток цикла событий): порция, `b''` — пока нет, `None` — конец."""
        found, data = self._inbox.try_dequeue()
        if found:
            return data
        return None if (self._closed or self._peer_closed) else b''

    def write_all(self, data):
        if self._closed:
            raise BrokenPipeError(f'конечная точка {self.name} закрыта')
        wait_until(lambda: self.write_gate or self._closed, DEADLINE)
        data = bytes(data)
        self.written.enqueue(data)
        self._peer._inbox.enqueue(data)
        self._peer._signal.set()

    def close(self):
        self._closed = True
        if self._peer is not None:
            self._peer._peer_closed = True
            self._peer._signal.set()
        self._signal.set()


def memory_endpoint_pair(name='pair'):
    """Две связанные стороны: что записано в одну, читается из другой."""
    left, right = MemoryEndpoint(f'{name}.kernel'), MemoryEndpoint(f'{name}.peer')
    left._peer, right._peer = right, left
    return left, right


class Peer:
    """Собеседник ядра по ту сторону канала: шлёт и принимает единицы нативного (или текстового) протокола."""

    def __init__(self, kernel, endpoint, protocol=PROTOCOL_NATIVE):
        self.kernel = kernel
        self.endpoint = endpoint
        self.protocol_kind = protocol
        if protocol == PROTOCOL_NATIVE:
            # Собеседник изображает соседний мир на этой машине: тело по ссылке на файл — достраиваемая единица
            # (1.15е §2.9), а не ошибка декодера.
            self.protocol = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                                    unpack_context=KernelUnpackContext(kernel, adopt_own_files=True),
                                                    kernel=kernel)
        else:
            self.protocol = TextTransportProtocol(unpack_context=KernelUnpackContext(kernel))
        self._decoder = self.protocol.decoder()
        self._units = []

    def send_raw(self, data):
        self.endpoint.write_all(data)

    def send_message(self, message):
        data, _holds = self.protocol.encode_message(message)
        self.send_raw(data)

    def send_object(self, value):
        data, _holds = self.protocol.encode_object(value)
        self.send_raw(data)

    def close(self):
        self.endpoint.close()

    def _pump(self, timeout):
        data = self.endpoint.read_step(timeout)
        if data:
            self._units.extend(self._decoder.feed(data))
        return data

    def units(self, seconds=0.3):
        """Всё, что ядро прислало за `seconds` (наблюдение, не ожидание освобождения): единицы по порядку."""
        import time
        stop = time.monotonic() + seconds
        while time.monotonic() < stop:
            self._pump(STEP)
        out, self._units = self._units, []
        return out

    def next_unit(self, predicate=lambda unit: True, seconds=DEADLINE):
        """Первая единица, удовлетворяющая предикату; не дождались — `None` (ассерт у теста)."""
        import time
        stop = time.monotonic() + seconds
        while True:
            for index, unit in enumerate(self._units):
                if predicate(unit):
                    del self._units[index]
                    return unit
            if time.monotonic() >= stop:
                return None
            self._pump(STEP)

    async def units_async(self, seconds=0.3):
        """`units` для асинхронного теста: поток цикла не блокируется (ждать поточным примитивом в нём нельзя)."""
        import asyncio
        import time
        stop = time.monotonic() + seconds
        while time.monotonic() < stop:
            self._pump_nowait()
            await asyncio.sleep(STEP)
        self._pump_nowait()
        out, self._units = self._units, []
        return out

    async def next_unit_async(self, predicate=lambda unit: True, seconds=DEADLINE):
        """`next_unit` для асинхронного теста."""
        import asyncio
        import time
        stop = time.monotonic() + seconds
        while True:
            self._pump_nowait()
            for index, unit in enumerate(self._units):
                if predicate(unit):
                    del self._units[index]
                    return unit
            if time.monotonic() >= stop:
                return None
            await asyncio.sleep(STEP)

    def _pump_nowait(self):
        while True:
            data = self.endpoint.try_read()
            if not data:
                return
            self._units.extend(self._decoder.feed(data))

    @staticmethod
    def is_wave(unit, kind=None):
        return unit.kind == KIND_OBJECT and isinstance(unit.value, Wave) and (kind is None or unit.value.kind == kind)

    @staticmethod
    def is_message(unit):
        return unit.kind == KIND_MESSAGE


class _ChannelsMixin:
    def make_channels_kernel(self, uplink=None, launch=None, attach=True, uplink_endpoint=None, **overrides):
        """Ядро на тест; `uplink` — протокол канала вверх (`native`/`text`) или `None`. Вернуть `(ядро, собеседник)`
        (собеседник — `None` без канала вверх). `uplink_endpoint` — готовая конечная точка канала вверх (вторая
        сторона — у другого ядра того же процесса или у теста): собеседника тогда нет."""
        import asyncio
        values = dict(block_header_size=HEADER, block_always_cold_threshold=THRESHOLD, block_chunk_size=1024,
                      block_swap_period=PERIOD, block_swap_start_percent=100, block_swap_start_bytes=1,
                      block_swap_target_percent=100, block_swap_target_bytes=1 << 40,
                      block_swap_hysteresis_percent=100, block_swap_hysteresis_bytes=1 << 30,
                      block_swap_dir=self._tmp_dir(), tools_timeout_tick=TICK, kernel_language='en')
        kernel_args = {key: overrides.pop(key) for key in ('boot_reads', 'bootlog_path') if key in overrides}
        values.update(overrides)
        peer = None
        spec = None
        if uplink_endpoint is not None:
            spec = UplinkSpec(uplink or PROTOCOL_NATIVE, endpoint=uplink_endpoint)
        elif uplink is not None:
            kernel_side, peer_side = memory_endpoint_pair('uplink')
            spec = UplinkSpec(uplink, endpoint=kernel_side)
        kernel = Kernel(settings=settings(**values), uplink=spec, launch=launch, **kernel_args)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        if uplink is not None and uplink_endpoint is None:
            peer = Peer(kernel, peer_side, uplink)
            self.addCleanup(peer.close)
        if attach and asyncio._get_running_loop() is not None:
            kernel.kernel_attach_event_loop_non_atomic()
        return kernel, peer

    def world(self, kernel, name='child'):
        """Канал мира вниз над парой в памяти: `(канал ядра, собеседник-ребёнок)`."""
        kernel_side, peer_side = memory_endpoint_pair(name)
        channel = kernel.channels.kernel_attach_world_channel_atomic(name, kernel_side, source=name)
        peer = Peer(kernel, peer_side)
        self.addCleanup(peer.close)
        return channel, peer


class ChannelsContractCase(_ChannelsMixin, ToolsContractCase):
    pass


class ChannelsAsyncContractCase(_ChannelsMixin, ToolsAsyncContractCase):
    pass
