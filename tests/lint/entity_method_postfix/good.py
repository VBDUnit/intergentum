# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные методы — с классом операции; чтения полей — свойства; приватное, служебное и датаклассы-значения — без правила."""
import dataclasses


@dataclasses.dataclass(frozen=True)
class MessageSnapshot:
    id: object

    def as_tuple(self):
        return (self.id,)


class Message:
    @property
    def author(self):
        return None

    def chunks_non_atomic(self):
        return ()

    def append_chunk_atomic(self, chunk):
        return None

    async def read_async(self, offset, size):
        return None

    def _mark_deleted(self):
        return None

    def __repr__(self):
        return 'Message'

    @staticmethod
    def check(value):
        return value


class Chunk:
    """Поверхность чтения чанка — поимённое исключение (ТЗ 1.15ж, пакет 6.11; вердикт 8.4)."""

    def try_read(self, offset, size):
        return None

    def try_read_all(self, limit=0):
        return None
