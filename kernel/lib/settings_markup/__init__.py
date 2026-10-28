# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разметка `#@` файлов настроек модулей (арх 060 «Разметка для интерфейса»; ТЗ `TZ_kernel_protected_settings` §2.8):
места значений в тексте, блоки разметки и секретные поля. Чистая либа ядра: файлов не читает, ядра не знает; только
stdlib. Сканер и блоки — копия либы модуля gui `modules/gui/lib/markup`."""
from .blocks import Block, blocks
from .scan import Leaf, MarkupSyntaxError, Scan, Target, scan
from .secrets import (ANY, EMPTY_LITERAL, MASK, MASK_LITERAL, SecretLeaf, matches_secret, replace_values, secret_leaves,
                      secret_patterns)

__all__ = ('Block', 'Leaf', 'MarkupSyntaxError', 'Scan', 'Target', 'blocks', 'scan', 'ANY', 'EMPTY_LITERAL', 'MASK',
           'MASK_LITERAL', 'SecretLeaf', 'matches_secret', 'replace_values', 'secret_leaves', 'secret_patterns')
