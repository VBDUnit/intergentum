# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер глобальных переменных (арх 040 §5): `manager` — подсистема, `values`/`errors` — правила и ошибки
(их импортируют и тела актов `global.var.*`), `model` — нагрузка события и волны рассылки, `hooks` — журнал
изменений и заявки корню; события паузы мира — `WORLD_PAUSED` / `WORLD_RESUMED`."""
from kernel.globals.model import (FAT_REQUEST, GLOBALS_SNAPSHOT_REQUEST, MIRROR_WAVE, PAUSE_SOURCE_NEIGHBOR,
                                  PAUSE_SOURCE_OWN, WORLD_PAUSED, WORLD_RESUMED, WorldPauseChangedPayload,
                                  mirror_wave_payload, store_root_identity)
from kernel.globals.values import KERNEL_LOCAL_PREFIX, LOCAL_PREFIX, is_store_local_name

__all__ = ('FAT_REQUEST', 'GLOBALS_SNAPSHOT_REQUEST', 'MIRROR_WAVE', 'store_root_identity', 'mirror_wave_payload', 'LOCAL_PREFIX',
           'KERNEL_LOCAL_PREFIX', 'is_store_local_name', 'WORLD_PAUSED', 'WORLD_RESUMED', 'PAUSE_SOURCE_OWN',
           'PAUSE_SOURCE_NEIGHBOR', 'WorldPauseChangedPayload')
