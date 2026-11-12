# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Откуда брать micro3d: соседняя папка (`lib/micro3d` рядом с `lib/micro3d_masks`, когда `lib` —
пакет), иначе — по короткому имени. Одно место на всю либу: **весь micro3d в масках — только
через `_lib`** (в модуле системы либа лежит пакетом, короткого имени там нет; динамический
импорт линтер системы не пускает)."""

try:
    from .. import micro3d
    from ..micro3d.scene.messages import Wording
except ImportError:
    import micro3d
    from micro3d.scene.messages import Wording

render_views = micro3d.render.views
