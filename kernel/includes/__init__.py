# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Включения файлов — семейство трёх функций над одним графом (арх 040 §6.3; ТЗ 1.12 §2.3; записка §7).

Двери `Kernel`: `kernel_collect_includes_async` (строит граф и кеш — единственное место семейства, где идёт ввод-
вывод по замыслу), `kernel_expand_includes_async` (разворачивает, чего нет в кеше — читает и кладёт),
`kernel_expand_includes_non_atomic` (только из кеша; на диск не ходит никогда).
"""
from kernel.includes.cache import IncludeCache, IncludeEntry
from kernel.includes.errors import (IncludeCycleError, IncludeError, IncludeLimitError, IncludeMissingError,
                                    IncludeNotCachedError, IncludeOutsideRootError)
from kernel.includes.options import DEFAULT, IncludeOptions

__all__ = [name for name in dir() if not name.startswith('_')]
