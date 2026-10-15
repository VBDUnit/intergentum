# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля-фикстуры: контекст из init и переключатели поломок (выставляет тест)."""

CTX = None
#: Функции состояния падают, пока флаг поднят.
STATE_RAISES = False
#: unload падает, пока флаг поднят.
UNLOAD_RAISES = False
