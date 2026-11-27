# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Категории памяти, которые сборщик может вернуть за границу процесса."""
from ._common import inventory, unavailable

# SMBIOS DSP0134, Memory Device (Type 17), Memory Type.
SMBIOS_TYPES = {
    0x0f: 'SDRAM', 0x11: 'RDRAM', 0x12: 'DDR', 0x13: 'DDR2', 0x14: 'DDR2',
    0x18: 'DDR3', 0x1a: 'DDR4', 0x1b: 'LPDDR', 0x1c: 'LPDDR2', 0x1d: 'LPDDR3',
    0x1e: 'LPDDR4', 0x20: 'HBM', 0x21: 'HBM2', 0x22: 'DDR5', 0x23: 'LPDDR5', 0x24: 'HBM3',
}
RAM_TYPES = frozenset(SMBIOS_TYPES.values()) | {'FPM', 'EDO', 'BEDO', 'XDR', 'LPDDR4X', 'LPDDR5X', 'WIDE-IO-2'}


def memory_type(label):
    if isinstance(label, str):
        label = label.strip().upper()
        if label in RAM_TYPES:
            return label
    return None


def memory_inventory(types, incomplete=False):
    types = set(types)
    known = sorted(kind for kind in types if kind is not None)
    if not known:
        return unavailable()
    return inventory([{'kind': kind} for kind in known], incomplete or None in types)
