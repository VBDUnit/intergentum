# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сообщения и жетоны для тестов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message

__all__ = ('text', 'token_bytes', 'TOKEN_SIZE')

#: Длина жетона запроса в тестах — 16 байт, как у жетонов мирового лока и рассылок ядра.
TOKEN_SIZE = 16


def text(*parts, author=None, identifier=None, time=None):
    """Сообщение из текстовых чанков — по одному на часть."""
    return Message(tuple(TextChunk(part) for part in parts), author=author, identifier=identifier, time=time)


def token_bytes(size=TOKEN_SIZE):
    """Случайный жетон (оснастка: ядро, которое дало бы акт `sys.random.bytes`, тесту не всегда нужно)."""
    return os.urandom(size)
