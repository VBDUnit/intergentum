# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал процесса вверх и дверь его владельца (ТЗ 1.14 §1 п.3; записка `design_process_rooms.md` §3).

`UplinkSpec` — что дал ядру хозяин: протокол (`--stdio_protocol`) и байты внешней среды `EnvironmentIO` — пару
функций «прочитать до N байт со сроком» и «записать байты» (записка `design_bootstrap_and_run.md` §2.1). Точка
входа даёт пару над своими stdin и сохранённым stdout, встраивающий — свою, тесты — пару в памяти. Нет спецификации
— канала вверх нет. Режимов «программа / библиотека» у ядра нет: разница — в том, что хозяин дал параметром.

`StdioHandleContext` — живой объект владельца канала, которого модуль получает захватом из `init`: только сообщения
протокола туда и обратно, владельческие объекты на приём и ответ на тот из них, что ждёт ответа (горячая загрузка —
`ApplySnapshot` с номером запроса, вердикт 1(в) разбора bootstrap). Произвольной отправки объектов у него нет по
построению — волну, подтверждение лока или кадр через него не положить. Погашен — любой вызов
`StdioHandleClosedError`."""
import dataclasses

from kernel.channels.errors import StdioHandleClosedError, error_text
from kernel.channels.node import PROTOCOLS


@dataclasses.dataclass(frozen=True, slots=True)
class EnvironmentIO:
    """Байты внешней среды — пара функций хозяина (зовут их только приватные акты `environment.*` из потоков канала):

    - `read(max_bytes, timeout)` → непустые байты не длиннее `max_bytes`; `b''` — за `timeout` секунд данных нет;
      `None` — конец потока. Срок обязателен: вечного ожидания в системе нет, поток канала читает квантами;
    - `write(data)` — записать байты целиком; собеседник закрыл поток — `BrokenPipeError`;
    - `close_write()` — по желанию: закрыть сторону записи, собеседнику — конец потока."""

    read: object
    write: object
    close_write: object = None

    def __post_init__(self):
        for name in ('read', 'write'):
            if not callable(getattr(self, name)):
                raise TypeError(f'байты внешней среды: {name} — вызываемое, получено '
                                f'{type(getattr(self, name)).__name__}')
        if self.close_write is not None and not callable(self.close_write):
            raise TypeError(f'байты внешней среды: close_write — вызываемое или None, получено '
                            f'{type(self.close_write).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class UplinkSpec:
    protocol: str
    environment: EnvironmentIO

    def __post_init__(self):
        if self.protocol not in PROTOCOLS:
            raise ValueError(f'протокол канала вверх — один из {PROTOCOLS}, получено {self.protocol!r}')
        if not isinstance(self.environment, EnvironmentIO):
            raise TypeError(f'канал вверх: байты внешней среды — EnvironmentIO, получено '
                            f'{type(self.environment).__name__}')


class StdioHandleContext:
    """Дверь владельца канала процесса (модуль, захвативший его в `init`)."""

    __slots__ = ('_channel', '_module', '_reply', '_dead')

    def __init__(self, channel, module, reply):
        self._channel = channel
        self._module = module
        self._reply = reply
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

    @property
    def carries_objects(self):
        """Протокол канала везёт объекты — а с ними и изменения ленты (второй уровень зеркала, ТЗ 1.15и)."""
        return self._channel.carries_objects

    async def pop_feed_unit_async(self):
        """Следующая единица ленты собеседника — сообщение или изменение ленты (`FeedChange`) в порядке прихода."""
        self._check()
        return await self._channel.pop_feed_unit_async()

    async def send_feed_change_async(self, change):
        self._check()
        await self._channel.send_feed_change_async(change)

    async def pop_owner_object_async(self):
        """Следующий владельческий объект: `LaunchParams` (заказ комнаты) или `Finish` (просьба завершиться)."""
        self._check()
        return await self._channel.pop_owner_object_async()

    def reply_to_owner_object(self, item, error=None):
        """Ответ родителю на владельческий объект, ждущий ответа (`ApplySnapshot` горячей загрузки): `error=None` —
        «применил», иначе отказ — текст или исключение (уйдёт классом и причиной). Объект без номера запроса (снимок
        при старте) ответа не ждёт — `ValueError`."""
        self._check()
        if getattr(item, 'request_id', None) is None:
            raise ValueError(f'владельческий объект {type(item).__name__} ответа не ждёт: номера запроса у него нет')
        if isinstance(error, BaseException):
            error = error_text(error)
        self._reply(item.request_id, item.initiator, error)

    def _kill(self):
        self._dead = True
