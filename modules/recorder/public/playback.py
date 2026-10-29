# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручки показа записи окну gui (протокол gui от 30.10 §3): gui тянет кадры и тела сам. Тела — в `playback.py`."""
from modules.recorder import playback


async def gui_playback_frames(recording, cursor, target, context):
    """→ `{'reset', 'frames', 'cursor', 'more'}` или `{'gone': True}`."""
    return await playback.frames(recording, cursor, target, context)


async def gui_playback_body(recording, token, offset, size, context):
    """→ байты окна тела или `None` (тела нет)."""
    return await playback.body(recording, token, offset, size, context)
