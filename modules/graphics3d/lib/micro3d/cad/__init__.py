# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""micro3d.cad — CAD-слой (ТЗ v2.1 §8).

ГЛАВНЫЙ ИНВАРИАНТ: `cad` НЕ импортирует `scene` и `render`. Доступны только
`brep`, `ops`, `geom`, `core`. Единственное окно наружу — `CADBody`, и это уже `scene`-код.
Проверяется `check_arch.py`.
"""
