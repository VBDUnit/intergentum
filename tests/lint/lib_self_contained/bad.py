# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа модуля знает о системе: ядро, слой примитивов, модули, сама себя по абсолютному имени."""
import kernel  # НАРУШЕНИЕ
from kernel.entities.chunks import TextChunk  # НАРУШЕНИЕ
from sync.collections import ReadWriteDict  # НАРУШЕНИЕ
from modules.demo.lib.demolib import values  # НАРУШЕНИЕ
import demolib.values  # НАРУШЕНИЕ
from demolib import values as own_values  # НАРУШЕНИЕ
import math

from . import sibling
from .values import Thing

__all__ = ['TextChunk', 'ReadWriteDict', 'values', 'own_values', 'math', 'sibling', 'Thing', 'kernel']
