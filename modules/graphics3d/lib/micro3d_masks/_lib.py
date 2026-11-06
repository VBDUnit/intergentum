# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Откуда брать micro3d: соседняя папка (`lib/micro3d` рядом с `lib/micro3d_masks`, когда `lib` —
пакет), иначе — по короткому имени. Одно место на всю либу."""

try:
    from .. import micro3d
except ImportError:
    import micro3d

render_views = micro3d.render.views
