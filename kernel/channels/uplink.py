# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал процесса вверх и дверь его владельца (ТЗ 1.14 §1 п.3; записка `design_process_rooms.md` §3).

`UplinkSpec` — что дала ядру точка входа: протокол собственных stdin/stdout (`--stdio_protocol`) и дескрипторы
(чтение — stdin, запись — сохранённая копия stdout); тесты дают готовую конечную точку. Нет спецификации — канала
вверх нет (встраивание: ядро чужой stdin не трогает, 070 §8).

`StdioHandleContext` — живой объект владельца канала, которого модуль получает захватом из `init`: только сообщения
протокола туда и обратно и владельческие объекты на приём. Отправки объектов у него нет по построению — волну,
подтверждение лока или кадр через него не положить. Погашен — любой вызов `StdioHandleClosedError`."""
import dataclasses

from kernel.channels.endpoint import ChannelEndpoint
from kernel.channels.errors import StdioHandleClosedError
from kernel.channels.node import PROTOCOLS


@dataclasses.dataclass(frozen=True, slots=True)
class UplinkSpec:
    protocol: str
    read_fd: int | None = None
    write_fd: int | None = None
    endpoint: ChannelEndpoint | None = None

    def __post_init__(self):
        if self.protocol not in PROTOCOLS:
            raise ValueError(f'протокол канала вверх — один из {PROTOCOLS}, получено {self.protocol!r}')
        if self.endpoint is None and (self.read_fd is None or self.write_fd is None):
            raise ValueError('канал вверх: нужны дескрипторы чтения и записи либо готовая конечная точка')
        if self.endpoint is not None and not isinstance(self.endpoint, ChannelEndpoint):
            raise TypeError(f'конечная точка — ChannelEndpoint, получено {type(self.endpoint).__name__}')


class StdioHandleContext:
    """Дверь владельца канала процесса (модуль, захвативший его в `init`)."""

    __slots__ = ('_channel', '_module', '_dead')

    def __init__(self, channel, module):
        self._channel = channel
        self._module = module
        self._dead = False

    def _check(self):
        if self._dead:
            raise StdioHandleClosedError(f'канал процесса: дверь модуля «{self._module}» погашена — модуль выгружен')

    @property
    def module(self):
        return self._module

    @property
    def is_closed(self):
        return self._dead or self._channel.is_closed

    @property
    def protocol_kind(self):
        return self._channel.protocol_kind

    async def pop_message_async(self):
        """Следующее сообщение собеседника (человек, MCP-клиент, родитель); конец потока — `TransportClosedError`."""
        self._check()
        return await self._channel.pop_message_async()

    async def send_message_async(self, message):
        self._check()
        await self._channel.send_message_async(message)

    async def pop_owner_object_async(self):
        """Следующий владельческий объект: `LaunchParams` (заказ комнаты) или `Finish` (просьба завершиться)."""
        self._check()
        return await self._channel.pop_owner_object_async()

    def _kill(self):
        self._dead = True
