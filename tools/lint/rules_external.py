# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер кода внешней среды в модулях (ТЗ 1.11г §1 п.11–14, §2.3).

Модуль прямо заявляет: «этот код я запускаю во внешней среде (в воркере пула), общаюсь с ним только актами; он не
часть системы, и требования к коду системы на него не распространяются». Заявление — файл с пометкой
`# external-environment` в шапке, любой файл в папке `external_environment` на любой глубине модуля или участок между
метками `# begin-external-environment-fragment` / `# end-external-environment-fragment`.

Правила системы во внешней среде молчат (`core.check_units`), действуют четыре правила этого файла:
- форма участка: только целые определения верхнего уровня, на верхнем уровне — только определения (импорт верхнего
  уровня исполнился бы в процессе системы при импорте файла), метки парные;
- во внешней среде не поднимают ядро системы — ни прямо, ни по цепочке импортов внутри репозитория;
- граница: обычный код не импортирует код внешней среды и не зовёт имена из участков;
- ссылка «класс внешней среды» (`ExternalClass('модуль', 'Класс')`) ведёт в код внешней среды к классу сеанса.
"""
import ast
import functools
import os

from tools.lint.core import (AREA_EXTERNAL, AREA_MODULES, EXTERNAL_DIR, MODULE_AREAS, Rule, Violation, call_name,
                             has_external_mark, is_external_rel, scan_fragments)

SRC_EXTERNAL = 'TZ_phase1_11d_multimodal_manager §1 п.11–14 (код внешней среды в модулях; до правки концепта 041)'
#: Пакеты репозитория, импорт из которых линтер прослеживает по цепочке.
REPO_ROOTS = ('kernel', 'sync', 'modules', 'launch')
#: Имя конструктора ссылки «класс внешней среды» в паспорте эффектора.
REFERENCE_CALL = 'ExternalClass'
#: Методы сеанса эффектора: класс внешней среды обязан иметь хотя бы один (или базовый класс, дающий их).
SESSION_METHODS = ('next', 'process', 'invoke')


# --- разбор и разрешение модулей ----------------------------------------------------------------------------------

def _module_file(root, dotted):
    """Файл модуля Питона в репозитории по точечному имени или `None`."""
    if not dotted or dotted.split('.')[0] not in REPO_ROOTS:
        return None
    base = os.path.join(root, *dotted.split('.'))
    for candidate in (base + '.py', os.path.join(base, '__init__.py')):
        if os.path.isfile(candidate):
            return candidate
    return None


@functools.lru_cache(maxsize=4096)
def _parsed(path, stamp):
    """Строки и дерево файла (кеш по пути и отметке изменения)."""
    with open(path, encoding='utf-8') as f:
        text = f.read()
    return text.splitlines(), ast.parse(text, filename=path)


def _load(path):
    stat = os.stat(path)
    return _parsed(path, (stat.st_mtime_ns, stat.st_size))


def _rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, '/')


def _file_is_external(root, path):
    lines, _tree = _load(path)
    return is_external_rel(_rel(root, path)) or (_rel(root, path).startswith('modules/') and has_external_mark(lines))


def _import_targets(node):
    """Полные имена, которые тянет узел импорта: `import a.b` → `a.b`; `from a import b` → `a`, `a.b`."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and not node.level and node.module:
        return [node.module] + [f'{node.module}.{alias.name}' for alias in node.names]
    return []


def _imports(tree):
    return [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]


def _raises_kernel(name):
    """Имя модуля поднимает ядро: сборка ядра, точки входа процессов, протокол модуля (`main.py`)."""
    parts = name.split('.')
    if parts[:2] == ['kernel', 'kernel'] or parts[0] == 'launch':
        return True
    return parts[0] == 'modules' and len(parts) >= 3 and parts[2] == 'main'


def _chain_to_kernel(root, name, seen):
    """Цепочка импортов от модуля `name` до подъёма ядра или `None` (внутри репозитория, без повторов)."""
    if _raises_kernel(name):
        return (name,)
    path = _module_file(root, name)
    if path is None or path in seen:
        return None
    seen.add(path)
    _lines, tree = _load(path)
    for node in _imports(tree):
        for target in _import_targets(node):
            tail = _chain_to_kernel(root, target, seen)
            if tail is not None:
                return (name,) + tail
    return None


def _fragment_names(lines, tree):
    """Имена определений верхнего уровня внутри участков внешней среды."""
    fragments, _errors = scan_fragments(lines)
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if any(begin <= node.lineno <= end for begin, end in fragments):
                names.add(node.name)
    return names


def _span(node):
    start = min([node.lineno] + [decorator.lineno for decorator in getattr(node, 'decorator_list', ())])
    return start, node.end_lineno


def _in_scope(unit, node):
    """Узел — код внешней среды: весь файл внешней среды или участок обычного файла."""
    return unit.area == AREA_EXTERNAL or unit.in_fragment(node.lineno)


# --- правила -------------------------------------------------------------------------------------------------------

def _check_fragment_shape(unit):
    out = [Violation(unit.rel, line, 0, RULE_FRAGMENT_SHAPE, text) for line, text in unit.fragment_errors]
    for begin, end in unit.fragments:
        for node in unit.tree.body:
            start, finish = _span(node)
            if finish < begin or start > end:
                continue
            if not (begin < start and finish < end):
                out.append(Violation(unit.rel, begin, 0, RULE_FRAGMENT_SHAPE,
                                     'участок режет определение: охватывает только целые определения верхнего уровня'))
            elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_FRAGMENT_SHAPE,
                                     f'на верхнем уровне участка — {type(node).__name__}: исполнится в процессе системы '
                                     f'при импорте файла; импорты — внутрь функций'))
    return out


def _check_no_kernel(unit):
    out = []
    root = unit.root
    for node in ast.walk(unit.tree):
        if not hasattr(node, 'lineno') or not _in_scope(unit, node):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for target in _import_targets(node):
                chain = _chain_to_kernel(root, target, set())
                if chain is not None:
                    detail = ' → '.join(chain)
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_KERNEL, detail))
                    break
        elif isinstance(node, ast.Call) and call_name(node) == 'Kernel':
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_KERNEL, 'Kernel(...)'))
    return out


def _check_boundary(unit):
    out = []
    root = unit.root
    for node in _imports(unit.tree):
        if unit.in_fragment(node.lineno):
            continue
        hit = None
        for target in _import_targets(node):
            if EXTERNAL_DIR in target.split('.'):
                hit = target
                break
            path = _module_file(root, target)
            if path is not None and _file_is_external(root, path):
                hit = target
                break
        if hit is None and isinstance(node, ast.ImportFrom) and not node.level and node.module:
            path = _module_file(root, node.module)
            if path is not None:
                lines, tree = _load(path)
                inside = _fragment_names(lines, tree)
                for alias in node.names:
                    if alias.name in inside:
                        hit = f'{node.module}.{alias.name}'
                        break
        if hit is not None:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_BOUNDARY, hit))
    own = _fragment_names(unit.lines, unit.tree)
    if own:
        for node in ast.walk(unit.tree):
            if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in own
                    and not unit.in_fragment(node.lineno)):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_BOUNDARY, node.id))
    return out


def _class_problem(unit, module, name):
    """Почему ссылка не ведёт к классу сеанса внешней среды (`None` — ведёт)."""
    if module == unit.dotted:
        lines, tree, external = unit.lines, unit.tree, unit.area == AREA_EXTERNAL
    else:
        path = _module_file(unit.root, module)
        if path is None:
            return f'модуля {module} нет в репозитории'
        lines, tree = _load(path)
        external = _file_is_external(unit.root, path)
    fragments, _errors = scan_fragments(lines)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            if not external and not any(begin <= node.lineno <= end for begin, end in fragments):
                return f'класс {module}.{name} — код системы, а не внешней среды'
            methods = {item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
            if not node.bases and not methods.intersection(SESSION_METHODS):
                return f'у класса {module}.{name} нет методов сеанса ({", ".join(SESSION_METHODS)}) и нет базового класса'
            return None
    return f'класса {name} на верхнем уровне {module} нет'


def _check_class_reference(unit):
    out = []
    for node in ast.walk(unit.tree):
        if not (isinstance(node, ast.Call) and call_name(node) == REFERENCE_CALL):
            continue
        args = node.args
        if len(args) != 2 or not all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CLASS_REFERENCE,
                                 'модуль и класс — строковые литералы: ссылку проверяет линтер, не исполнение'))
            continue
        problem = _class_problem(unit, args[0].value, args[1].value)
        if problem is not None:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CLASS_REFERENCE, problem))
    return out


RULE_FRAGMENT_SHAPE = Rule(
    'external_fragment_shape', SRC_EXTERNAL, MODULE_AREAS,
    'участок внешней среды не по форме', _check_fragment_shape, external=True, world=True)
RULE_NO_KERNEL = Rule(
    'external_no_kernel', SRC_EXTERNAL, (AREA_EXTERNAL,) + MODULE_AREAS,
    'код внешней среды поднимает ядро системы', _check_no_kernel, external=True, world=True)
RULE_BOUNDARY = Rule(
    'external_boundary', SRC_EXTERNAL, MODULE_AREAS,
    'код системы лезет в код внешней среды мимо ссылки «класс внешней среды»', _check_boundary, external=True, world=True)
RULE_CLASS_REFERENCE = Rule(
    'external_class_reference', SRC_EXTERNAL, MODULE_AREAS,
    'ссылка «класс внешней среды» не ведёт к классу сеанса внешней среды', _check_class_reference, external=True, world=True)

RULES = [RULE_FRAGMENT_SHAPE, RULE_NO_KERNEL, RULE_BOUNDARY, RULE_CLASS_REFERENCE]
