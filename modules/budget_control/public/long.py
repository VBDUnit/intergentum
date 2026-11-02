# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Долгие публичные функции (арх §8): ручной сброс статьи (модель «кредитов»: оплатил новый лям — сбросил счёт) и
CSV-слепок затрат."""
from kernel.entities.identifiers import Identifier
from modules.budget_control import periods, state


def _id(value):
    return value if isinstance(value, Identifier) else Identifier.parse(str(value))


def budget_reset(room_id, article):
    """Сброс статьи комнаты с собственным бюджетом статьи → `True`; иначе `False` + WARNING."""
    ctx = state.CTX
    return periods.reset(ctx, ctx.kernel_get_activity_atomic(_id(room_id)), str(article).casefold())


async def budget_snapshot(room_id=None, filepath=None):
    """CSV-слепок поддерева комнаты (None — мир процесса) → путь файла (`''` — писать некуда)."""
    return await periods.snapshot_async(state.CTX, _id(room_id) if room_id is not None else None, filepath)
