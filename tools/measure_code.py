# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Измерение объёма Python-кода по каталогам.

Запуск:
    python tools/measure_code.py            # всё репо, включая код из modules/*/lib
    python tools/measure_code.py kernel     # только ядро
    python tools/measure_code.py --json     # вывод в JSON для отчёта

Считаются ВСЕ .py-файлы репо (кроме __pycache__/.git/venv), включая код
собственных либ из modules/<имя>/lib/... — он учитывается и приписывается
строке своего модуля (modules/<имя>), а не выносится отдельной строкой.

Метрики на файл:
    lines   — всего строк
    code    — "живые" строки (не пустые, не чистый комментарий)
    funcs   — функции + async-функции (AST)
    classes — классы (AST)
"""
from __future__ import annotations

import ast
import json
import pathlib
import sys
from collections import defaultdict


def _count_file(path: pathlib.Path):
    src = path.read_text(encoding="utf-8", errors="replace")
    lines = src.splitlines()
    funcs = classes = 0
    try:
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs += 1
            elif isinstance(node, ast.ClassDef):
                classes += 1
    except SyntaxError:
        pass
    code = sum(1 for l in lines if l.strip() and not l.strip().startswith("#"))
    return {"lines": len(lines), "code": code, "funcs": funcs, "classes": classes}


def _top_zone(path: pathlib.Path, root: pathlib.Path) -> str:
    """Определяет зону: продукт / tools / tests / modules / прочее."""
    rel = path.relative_to(root)
    parts = rel.parts
    if not parts:
        return "root"
    first = parts[0]
    if first in ("kernel", "sync"):
        return f"product/{first}"
    if first == "tools":
        return "tools"
    if first == "tests":
        return "tests"
    if first == "modules":
        # modules/<name>/lib/... — код собственных либ: учитываем и приписываем
        # строке своего модуля (modules/<name>), а не отдельной строкой.
        if len(parts) >= 3 and parts[2] == "lib":
            return f"modules/{parts[1]}"
        return "modules"
    return first


def measure(root: str):
    root = pathlib.Path(root).resolve()
    stats = defaultdict(lambda: {"files": 0, "lines": 0, "code": 0, "funcs": 0, "classes": 0})

    for p in sorted(root.rglob("*.py")):
        # Пропускаем кэш и виртуальные окружения
        if any(part in ("__pycache__", ".git", "venv", ".venv") for part in p.parts):
            continue
        s = _count_file(p)
        zone = _top_zone(p, root)
        d = stats[zone]
        d["files"] += 1
        d["lines"] += s["lines"]
        d["code"] += s["code"]
        d["funcs"] += s["funcs"]
        d["classes"] += s["classes"]

    return stats


def _print_table(stats):
    header = f"{'Зона':<28} {'Файлы':>6} {'Строк':>7} {'Кода':>7} {'Ф-ций':>6} {'Классов':>8}"
    print(header)
    print("-" * len(header))
    total = [0] * 5
    for zone in sorted(stats):
        s = stats[zone]
        vals = [s["files"], s["lines"], s["code"], s["funcs"], s["classes"]]
        print(f"{zone:<28} {vals[0]:>6} {vals[1]:>7} {vals[2]:>7} {vals[3]:>6} {vals[4]:>8}")
        for i, v in enumerate(vals):
            total[i] += v
    print("-" * len(header))
    print(f"{'ИТОГО':<28} {total[0]:>6} {total[1]:>7} {total[2]:>7} {total[3]:>6} {total[4]:>8}")


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    as_json = "--json" in argv
    root = args[0] if args else "."

    stats = measure(root)
    if as_json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    else:
        _print_table(stats)


if __name__ == "__main__":
    main(sys.argv[1:])
