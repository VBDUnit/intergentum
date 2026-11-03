# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Медленный провайдер стенда: ждёт событие, которое никто не взводит, пока его не отменит срок модуля поиска.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from sync.async_floor import AsyncManualResetEvent

#: Событие «отпустить»: стенд его не взводит — провайдер висит до отмены по сроку.
RELEASE = AsyncManualResetEvent('search-stand.slow.release')


def _waiting():
    return not RELEASE.is_set()


async def search(ctx, query):
    await RELEASE.wait(_waiting, 0.05)
    return []
