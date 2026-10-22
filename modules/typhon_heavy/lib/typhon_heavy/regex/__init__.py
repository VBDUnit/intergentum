# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — TyphonRegex (выставляется в язык как пространство `tre`, аналог `re` в Python).

Полноценный регекс-движок с бэктрекингом, где КАЖДЫЙ шаг под серотонином. Конвейер:
  паттерн (строка) → ПАРСЕР → AST → КОМПИЛЯТОР → байткод → МАТЧЕР-ВМ → результат.

Лексера нет намеренно: регекс контекстно-зависим (символ `*` — то квантор, то литерал), поэтому
рекурсивный спуск идёт прямо по символам.
"""

from .parser import parse, parse_with_meta            # паттерн → AST
from .compiler import compile                         # AST → байткод
from .vm import search, match, fullmatch                         # байткод + строка → совпадение
from . import ast_nodes                               # узлы дерева
from . import bytecode                                # набор инструкций

__all__ = ["parse", "parse_with_meta", "compile", "search", "match", "fullmatch", "ast_nodes", "bytecode"]
