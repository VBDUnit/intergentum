# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт модуля: удвоить число; затеняющее тело имени узла."""


def double(x):
    return int(x) * 2


def zoo_hostname(original):
    """Затенение `sys.hostname`: оригинал зовётся, ответ помечается."""
    return f'zoo:{original()}'
