# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченный обход записей SMBIOS по длинам и границам строк."""
from ._memory_types import SMBIOS_TYPES, memory_inventory


def structures(table):
    start = 0
    while start < len(table):
        if start + 4 > len(table):
            raise ValueError('truncated SMBIOS header')
        kind, size = table[start:start + 2]
        end = start + size
        if size < 4 or end + 2 > len(table):
            raise ValueError('invalid SMBIOS structure size')
        finish = table.find(b'\0\0', end)
        if finish < 0:
            raise ValueError('unterminated SMBIOS structure')
        if kind == 127:  # End-of-Table.
            return
        yield kind, table[start:end], table[end:finish]
        start = finish + 2


def memory_devices(table):
    types = set()
    incomplete = False
    try:
        for kind, data, _strings in structures(table):
            if kind != 17:
                continue
            if len(data) < 0x0e:
                incomplete = True
                continue
            if data[0x0c:0x0e] == b'\0\0':  # Размер 0 обозначает пустой слот.
                continue
            types.add(SMBIOS_TYPES.get(data[0x12]) if len(data) > 0x12 else None)
    except ValueError:
        incomplete = True
    return memory_inventory(types, incomplete)
