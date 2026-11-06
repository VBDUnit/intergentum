# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.fmt — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma




# ─────────────────────────────────────────────────────────────────────────────
# 16. СЕМАНТИЧЕСКИЙ ТЕКСТ-ДАМП СЦЕНЫ (PLAN §6½.3): компактное текстовое описание
#     структуры для контекста LLM. НЕ JSON (скобки/base64 = токен-ловушка), а
#     дерево с отступами. ASCII-safe (x вместо ×, deg вместо °). Под серотонином.
#     Дополняет ASCII-рендер: тот показывает КАК выглядит, этот — из ЧЕГО состоит.
# ─────────────────────────────────────────────────────────────────────────────

def _fmt(v):
    return "%.3g" % (v,)


def _vec3(t):
    return "(%s, %s, %s)" % (_fmt(t[0]), _fmt(t[1]), _fmt(t[2]))
