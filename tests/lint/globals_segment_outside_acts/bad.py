# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прямой доступ к сегменту глобальных мимо актов `global.var.*` (навык `globals-manager`, догма 1)."""
import importlib

from sync.shared_memory import SharedSegment  # НАРУШЕНИЕ
import sync.shared_memory  # НАРУШЕНИЕ

store = importlib.import_module('kernel.acts.builtin.global.store')  # НАРУШЕНИЕ
