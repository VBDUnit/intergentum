# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери — единственный путь библиотеки во внешний мир (§9 ТЗ)."""

from typing import Iterable, Protocol, runtime_checkable

__all__ = ['Doors', 'RecvBuffer']


@runtime_checkable
class Doors(Protocol):
    """Объект, через который библиотека ходит наружу. Передаётся вызывающим."""

    def connect(self, host: str, port: int, timeout: float) -> object:
        """Открыть TCP-соединение до сервера. Возвращает непрозрачную ручку."""

    def send(self, handle: object, data: bytes, timeout: float) -> None:
        """Отправить все байты."""

    def recv(self, handle: object, max_bytes: int, timeout: float) -> bytes:
        """Принять от 1 до max_bytes байт; b'' — собеседник закрыл соединение."""

    def close(self, handle: object) -> None:
        """Закрыть; повторный вызов — без ошибки."""

    def random_bytes(self, n: int) -> bytes:
        """n криптографически стойких случайных байт."""

    def now(self) -> float:
        """Текущее время, секунды эпохи UTC."""

    def trusted_roots(self) -> Iterable[bytes]:
        """Корневые сертификаты (DER)."""

    # Необязательная дверь (не входит в Protocol, ищется через getattr):
    # def fetch_intermediate(self, url: str, timeout: float) -> bytes


class RecvBuffer:
    """Буфер приёма поверх двери recv: «дай ровно n байт»."""

    __slots__ = ('_doors', '_handle', '_buf', '_pos', 'eof')

    def __init__(self, doors, handle):
        self._doors = doors
        self._handle = handle
        self._buf = bytearray()
        self._pos = 0
        self.eof = False

    def _fill(self, timeout: float) -> bool:
        if self.eof:
            return False
        chunk = self._doors.recv(self._handle, 65536, timeout)
        if not isinstance(chunk, (bytes, bytearray)):
            raise TypeError(f'дверь recv вернула {type(chunk).__name__} вместо bytes')
        if not chunk:
            self.eof = True
            return False
        if self._pos > 65536:
            del self._buf[:self._pos]
            self._pos = 0
        self._buf += chunk
        return True

    def available(self) -> int:
        return len(self._buf) - self._pos

    def read_exact(self, n: int, timeout: float) -> bytes | None:
        """Ровно n байт, или None, если соединение закрылось до них (частичные данные остаются)."""
        while len(self._buf) - self._pos < n:
            if not self._fill(timeout):
                return None
        out = bytes(self._buf[self._pos:self._pos + n])
        self._pos += n
        return out

    def peek_or_fill(self, timeout: float) -> bool:
        """Есть ли хоть один байт (дочитывает при необходимости)."""
        if len(self._buf) > self._pos:
            return True
        return self._fill(timeout)
