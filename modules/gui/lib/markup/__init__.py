# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа модуля gui: разметка `#@` файлов настроек (канон: `appendix_gui_settings_markup.md`) — места значений в тексте,
блоки разметки и их цели, маска секретов на границе с браузером.

Чистая либа: файлов не читает и не пишет, ядра не знает; только stdlib (`tomllib` для тел блоков и экранов ключей)."""
from .blocks import Block, blocks
from .scan import Leaf, MarkupSyntaxError, Scan, Target, scan
from .secrets import MASK, MaskWithoutValueError, mask, secret_patterns, unmask

__version__ = '0.1.0'

__all__ = ('Block', 'Leaf', 'MASK', 'MarkupSyntaxError', 'MaskWithoutValueError', 'Scan', 'Target', 'blocks', 'mask',
           'scan', 'secret_patterns', 'unmask')
