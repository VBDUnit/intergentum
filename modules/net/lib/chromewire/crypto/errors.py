# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исключения криптографии."""

from ..errors import ProtocolError

__all__ = ['InvalidTag', 'InvalidSignature', 'InvalidKey']


class InvalidTag(ProtocolError):
    """Тег AEAD не совпал: запись повреждена или подделана (алерт bad_record_mac)."""

    def __init__(self, message: str):
        super().__init__(message, alert=20)


class InvalidSignature(ValueError):
    """Подпись не верна. Не OSError: решение «принять/отвергнуть» принимает вызывающий слой."""


class InvalidKey(ValueError):
    """Ключ или точка некорректны (не на кривой, вне диапазона, нулевой общий секрет…)."""
