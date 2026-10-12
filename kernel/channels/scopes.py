# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Охваты запроса (ТЗ 1.15е §2.2) — отдельным модулем без импортов ядра: виды канала (`kinds.py`) тянут настройки
снимков, а подсистема снимков (факты, материализация) шлёт запросы и знает охват; через `kinds.py` это кольцо.

`tree` — всему дереву во все стороны (перепись по `forwarded`); `world` — адресно миру по таблице поддерева;
`root` — корню дерева (вверх, пока есть канал вверх; корень — себе).
"""
SCOPE_TREE = 'tree'
SCOPE_WORLD = 'world'
SCOPE_ROOT = 'root'
SCOPES = (SCOPE_TREE, SCOPE_WORLD, SCOPE_ROOT)
