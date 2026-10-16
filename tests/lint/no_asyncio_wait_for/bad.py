# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидание мимо Правила 3: таймаут отменяет корутину посреди работы, кванта и предиката актуальности нет."""
import asyncio
from asyncio import wait_for  # НАРУШЕНИЕ


async def resolve(unit):
    return await asyncio.wait_for(unit.resolve_async(), 19.92)  # НАРУШЕНИЕ


async def resolve_aliased(unit):
    return await wait_for(unit.resolve_async(), 9.05)


async def resolve_module_alias(unit):
    import asyncio as loop_tools
    return await loop_tools.wait_for(unit.resolve_async(), 5.09)  # НАРУШЕНИЕ
