# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул, живущий до отмены."""
import asyncio

DESCRIPTION = {"ru": "спит до отмены", "en": "sleeps until cancelled"}


async def body(**kwargs):
    while True:
        await asyncio.sleep(0.01)


async def stubborn_body(**kwargs):
    """Упрямое тело: первую отмену глотает и спит дальше — так ожидание выгрузки доходит до дедлайна."""
    try:
        while True:
            await asyncio.sleep(0.01)
    except asyncio.CancelledError:
        pass
    while True:
        await asyncio.sleep(0.01)
