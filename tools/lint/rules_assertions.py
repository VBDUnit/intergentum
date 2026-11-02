# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опасные утверждения в правах на тулы (решение владельца 02.11): ограничение аргумента, которое не ограничивает
ничего (`const.true`), выкидывает всю механику прав — проверку аргументов деревьями утверждений. Перечень опасных
утверждений с предупреждениями — `tools/lint/data/dangerous_assertions.txt` (строка: имя, табуляция, предупреждение).
На этапе разработки системы употребление — отказ; потом правило станет предупреждением.

- `dangerous_assertion` (по файлу): строковый литерал кода модуля с именем опасного утверждения — права, собранные
  кодом (`assert: const.true` в тексте права).
- `dangerous_assertion_in_rights` (по репозиторию): файлы прав модулей — роли (`.roles/*.md`), навыки
  (`.skills/**/*.md`), права GUI-активности (`.gui/rights/*.yaml`). В markdown судятся шапка роли и блоки кода (права и
  их примеры), проза — нет: она вправе назвать опасное утверждение, объясняя запрет.

Имя опознаётся целым словом: `const.true` — да, `const.trueish` и `xconst.true` — нет. Политики модулей (деревья отбора,
а не права) правило не смотрит."""
import ast
import os
import re

from tools.lint.core import MODULE_AREAS, Rule, Violation

SRC = ('решение владельца 02.11 (разбор трассы fir): ограничение аргумента права обязано ограничивать; перечень — '
       'tools/lint/data/dangerous_assertions.txt; навык tool-rights')
LIST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'dangerous_assertions.txt')
#: Файлы прав модулей: путь от папки модуля → подходит ли.
RIGHTS_DIRS = ('.roles', '.skills', os.path.join('.gui', 'rights'))
RIGHTS_SUFFIXES = ('.md', '.yaml', '.yml')


def read_list(path=LIST_FILE):
    """Перечень → `{имя: предупреждение}`; строка не по форме — `ValueError` с номером (порча не пропускает молча)."""
    found = {}
    with open(path, encoding='utf-8') as stream:
        for number, line in enumerate(stream, 1):
            line = line.rstrip('\n')
            if not line.strip() or line.startswith('#'):
                continue
            name, tab, warning = line.partition('\t')
            if not tab or not name.strip() or not warning.strip() or name != name.strip():
                raise ValueError(f'{path}:{number}: строка — «имя<TAB>предупреждение», получено {line!r}')
            found[name] = warning.strip()
    return found


def _pattern(names):
    return re.compile(r'(?<![\w.])(' + '|'.join(re.escape(name) for name in sorted(names)) + r')(?![\w.])')


def find(text, names):
    """Употребления опасных утверждений в тексте → `[(строка, колонка, имя)]`."""
    if not names:
        return []
    pattern = _pattern(names)
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        out.extend((number, match.start(), match.group(1)) for match in pattern.finditer(line))
    return out


def _check_code(unit):
    names = read_list()
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for _line, _col, name in find(node.value, names):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CODE, f'{name}: {names[name]}'))
    return out


def rights_files(root):
    """Файлы прав модулей: `modules/<модуль>/{.roles,.skills,.gui/rights}/**` с суффиксами прав."""
    base = os.path.join(root, 'modules')
    if not os.path.isdir(base):
        return []
    out = []
    for module in sorted(os.listdir(base)):
        for folder in RIGHTS_DIRS:
            top = os.path.join(base, module, folder)
            for dirpath, _dirnames, filenames in os.walk(top):
                out.extend(os.path.join(dirpath, name) for name in sorted(filenames) if name.endswith(RIGHTS_SUFFIXES))
    return out


def check_rights(root, units):
    names = read_list()
    out = []
    for path in rights_files(root):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        out.extend(Violation(rel, line, col, RULE_RIGHTS, f'{name}: {names[name]}')
                   for line, col, name in find(rights_text(path, text), names))
    return out


def rights_text(path, text):
    """Где в файле живут права. YAML (`.gui/rights`) — весь файл. Markdown (роль, навык) — шапка роли между `---` и
    блоки кода (` ``` `), где лежат права и их примеры; прозу линтер не судит — она вправе назвать опасное утверждение,
    объясняя, почему его нельзя. Строки вне прав заменяются пустыми: номера строк нарушений — настоящие."""
    if not path.endswith('.md'):
        return text
    lines = text.split('\n')
    keep = [False] * len(lines)
    if lines and lines[0].strip() == '---':
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), len(lines))
        keep[:end + 1] = [True] * (end + 1)
    inside = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith('```'):
            inside = not inside
            keep[index] = True
        elif inside:
            keep[index] = True
    return '\n'.join(line if kept else '' for line, kept in zip(lines, keep))


RULE_CODE = Rule('dangerous_assertion', SRC, MODULE_AREAS,
                 'опасное утверждение в правах, собранных кодом модуля: ограничение аргумента не ограничивает ничего',
                 _check_code)
RULE_RIGHTS = Rule('dangerous_assertion_in_rights', SRC, MODULE_AREAS,
                   'опасное утверждение в файле прав модуля (роль, навык, права GUI-активности)', lambda unit: [])

RULES = [RULE_CODE]
REPO_RULES = [(RULE_RIGHTS, check_rights)]
