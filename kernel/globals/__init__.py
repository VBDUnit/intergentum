# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер глобальных переменных (арх 040 §5): `manager` — подсистема, `values`/`errors` — правила и ошибки
(их импортируют и тела актов `global.var.*`), `model` — нагрузка события и волны рассылки, `hooks` — журнал
изменений и заявки корню."""
from kernel.globals.model import FAT_REQUEST_WAVE, MIRROR_WAVE, fat_request_payload, mirror_wave_payload
from kernel.globals.values import KERNEL_LOCAL_PREFIX, LOCAL_PREFIX, is_store_local_name

__all__ = ('FAT_REQUEST_WAVE', 'MIRROR_WAVE', 'fat_request_payload', 'mirror_wave_payload', 'LOCAL_PREFIX',
           'KERNEL_LOCAL_PREFIX', 'is_store_local_name')
