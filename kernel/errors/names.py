# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена событий воронки без импорта менеджера: их читает менеджер событий, который стартует раньше воронки и не может
импортировать её пакет при загрузке (цикл импортов `kernel.events` ↔ `kernel.errors`)."""

#: Каталог событий, строки 26–27 (вердикт 4 открытия 1.16).
ERROR_REPORTED_ATOMIC_NAME = 'error_reported_atomic'
ERROR_REPORTED_NON_ATOMIC_NAME = 'error_reported_non_atomic'
ERROR_EVENT_NAMES = frozenset((ERROR_REPORTED_ATOMIC_NAME, ERROR_REPORTED_NON_ATOMIC_NAME))
