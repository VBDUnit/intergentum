# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручки показа записи окну gui (протокол gui §5г «мир модуля в окне»; источник — имя записи): gui тянет кадры и тела сам. Тела — в `playback.py`."""
from modules.recorder import playback


async def gui_world_view_frames(source, cursor, target, context):
    """→ `{'reset', 'frames', 'cursor', 'more'}` или `{'gone': True}`."""
    return await playback.frames(source, cursor, target, context)


async def gui_world_view_body(source, token, offset, size, context):
    """→ байты окна тела или `None` (тела нет)."""
    return await playback.body(source, token, offset, size, context)
