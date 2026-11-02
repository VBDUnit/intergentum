# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Упаковка отсчётов в s16 и раскладки каналов WAV/FLAC."""

_wav__ROLE_LAYOUTS = {1: ['mono'], 2: ['left', 'right'], 3: ['left', 'right', 'center'], 4: ['left', 'right', 'back-left', 'back-right'], 5: ['left', 'right', 'center', 'back-left', 'back-right'], 6: ['left', 'right', 'center', 'lfe', 'back-left', 'back-right'], 8: ['left', 'right', 'center', 'lfe', 'back-left', 'back-right', 'surround-left', 'surround-right']}


def _wav__roles(channels: int) -> list:
    if channels in _wav__ROLE_LAYOUTS:
        return list(_wav__ROLE_LAYOUTS[channels])
    return [f'ch{i}' for i in range(channels)]


def _flac__wav_roles(channels):
    layouts = {1: ['mono'], 2: ['left', 'right'], 3: ['left', 'right', 'center'], 4: ['left', 'right', 'back-left', 'back-right'], 5: ['left', 'right', 'center', 'back-left', 'back-right'], 6: ['left', 'right', 'center', 'lfe', 'back-left', 'back-right'], 8: ['left', 'right', 'center', 'lfe', 'back-left', 'back-right', 'surround-left', 'surround-right']}
    return layouts.get(channels, [f'ch{i}' for i in range(channels)])


def _aac__pack_s16(pcm, out, bpos):
    """Вещественные отсчёты (единицы int16) -> s16 LE с клиппингом."""
    for s in pcm:
        si = int(s + 0.5) if s >= 0 else int(s - 0.5)
        if si > 32767:
            si = 32767
        elif si < -32768:
            si = -32768
        si &= 65535
        out[bpos] = si & 255
        out[bpos + 1] = si >> 8 & 255
        bpos += 2
    return bpos
