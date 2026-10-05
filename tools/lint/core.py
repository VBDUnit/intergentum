# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая база линтеров: области репозитория, загрузчик файлов, правило как данные, диагностика.

Правило — запись данных (`Rule`), а не ветка `if` в обходчике: так видно, какие правила канона покрыты,
и так их экспортирует реестр `LINT_RULES.md`. Детекция — по синтаксическому дереву (`ast` из stdlib):
регулярка по тексту ловит слово в комментарии и пропускает `from asyncio import Lock as L`.

Подавляющих комментариев (`# noqa`, `# lint: off`) в системе не существует: если код нарушает канон,
правится код, а не подавляется диагностика; если неправ канон — вердикт архитектора, а не исключение в
линтере. Исключения бывают только областью (`scope`) и только те, что назвал канон.
"""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: Области репозитория. Область — это не «папка», а ответ на вопрос «по каким правилам живёт этот файл».
AREA_SYNC = 'sync'                  # слой примитивов синхронизации: ему одному можно голые потоки
AREA_KERNEL = 'kernel'              # ядро
AREA_KERNEL_ACT_BODIES = 'kernel/acts/builtin'   # тела встроенных актов: единственная дверь наружу
AREA_MODULES = 'modules'            # модули
AREA_TOOLS = 'tools'                # оснастка РАЗРАБОТКИ системы (не тулы агентов — те в modules/*/tools/)
AREA_TESTS = 'tests'                # тесты
AREA_LAUNCH = 'launch'              # точки входа процессов — до-ядерный код (канон 070 §2; вердикт при сдаче 1.11в)

#: Код самой системы: здесь действуют все запреты канона без скидок.
SYSTEM_AREAS = (AREA_SYNC, AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES, AREA_LAUNCH)
#: Оснастка разработки. Вердикт архитектора (фаза 0, заход 01): `tools/` и `tests/` — не система;
#: им можно то, что системе нельзя (печать на экран, чтение переменных окружения).
DEV_AREAS = (AREA_TOOLS, AREA_TESTS)
#: Все области, где вообще живёт код репозитория.
ALL_AREAS = SYSTEM_AREAS + DEV_AREAS

#: Фикстуры правил (`tests/lint/<id>/bad.py`) — намеренно грязный код, данные тестов, а не код системы:
#: линтер по ним не ходит, иначе он вечно красный на собственных тестах.
FIXTURES_PREFIX = 'tests/lint/'
#: Папки, которых нет в обходе никогда.
SKIP_DIRS = {'.git', '__pycache__', 'node_modules', '.venv'}


class Violation:
    """Одно нарушение: где, какое правило, что именно и откуда правило взялось."""

    def __init__(self, rel, line, col, rule, detail=''):
        self.rel = rel
        self.line = line
        self.col = col
        self.rule = rule
        self.detail = detail

    def format(self):
        """Строка диагностики: путь:строка:колонка: [id] сообщение — источник."""
        detail = f' ({self.detail})' if self.detail else ''
        return f'{self.rel}:{self.line}:{self.col}: [{self.rule.id}] {self.rule.message}{detail} — {self.rule.source}'


class Rule:
    """Правило линтера как запись данных.

    `id` — короткое имя (оно же имя папки фикстур `tests/lint/<id>/`);
    `source` — дословный адрес канона, который правило принуждает;
    `scope` — области, где правило действует;
    `check` — функция «разобранный файл → список нарушений»;
    `message` — текст диагностики.
    """

    def __init__(self, id, source, scope, message, check):
        self.id = id
        self.source = source
        self.scope = tuple(scope)
        self.message = message
        self.check = check

    def applies_to(self, unit):
        return unit.area in self.scope


class FileUnit:
    """Разобранный файл: путь, область, дерево, строки. Парсится один раз на все правила."""

    def __init__(self, path, rel, area, text, tree):
        self.path = path
        self.rel = rel
        self.area = area
        self.text = text
        self.lines = text.splitlines()
        self.tree = tree

    @property
    def is_module_main(self):
        """`modules/<имя>/main.py` — единственное место протокола и регистраций модуля (`modules` §3)."""
        parts = self.rel.split('/')
        return len(parts) == 3 and parts[0] == AREA_MODULES and parts[2] == 'main.py'

    @property
    def module_name(self):
        """Имя модуля, которому принадлежит файл, или `None`."""
        parts = self.rel.split('/')
        return parts[1] if len(parts) > 2 and parts[0] == AREA_MODULES else None


def area_of(rel):
    """Область файла по его пути от корня репозитория; `None` — файл вне областей кода."""
    if rel.startswith(FIXTURES_PREFIX):
        return None
    if rel.startswith('kernel/acts/builtin/'):
        return AREA_KERNEL_ACT_BODIES
    top = rel.split('/')[0]
    return top if top in (AREA_SYNC, AREA_KERNEL, AREA_MODULES, AREA_TOOLS, AREA_TESTS, AREA_LAUNCH) else None


def collect(root=ROOT, scope=None):
    """Собрать и разобрать файлы кода; `scope` — имя области или `None` (все области)."""
    units = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
        for name in sorted(filenames):
            if not name.endswith('.py'):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            area = area_of(rel)
            if area is None:
                continue
            if scope and scope != 'all' and not area.startswith(scope):
                continue
            units.append(parse(path, rel, area))
    return units


def parse(path, rel, area):
    """Разобрать один файл в `FileUnit`; синтаксическая ошибка — не наше дело, пусть падает громко."""
    with open(path, encoding='utf-8') as f:
        text = f.read()
    return FileUnit(path, rel, area, text, ast.parse(text, filename=rel))


def check_units(units, rules):
    """Применить правила к файлам; порядок — по `id` правила, затем по пути."""
    found = []
    for rule in sorted(rules, key=lambda r: r.id):
        for unit in units:
            if rule.applies_to(unit):
                found.extend(rule.check(unit))
    return found


def own_nodes(func):
    """Узлы тела функции БЕЗ вложенных функций и лямбд: их тела исполняются не здесь и не сейчас."""
    stack = list(func.body)
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            stack.append(child)


def call_name(node):
    """Имя вызываемого: `f()` -> `f`, `obj.f()` -> `f`, иначе `None`."""
    func = node.func if isinstance(node, ast.Call) else node
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def dotted(node):
    """Полное точечное имя узла-атрибута: `os.path.join` -> `os.path.join`; иначе `None`."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return '.'.join(reversed(parts))


def param_names(func):
    """Имена всех параметров функции — для запрета вызова callable-параметра в атомарной."""
    args = func.args
    names = [a.arg for a in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)]
    if args.vararg:
        names.append(args.vararg.arg)
    if args.kwarg:
        names.append(args.kwarg.arg)
    return set(names)


def postfix_of(name):
    """Классовый постфикс имени функции ядра или события; `None` — постфикса нет."""
    for suffix in ('_long_atomic', '_non_atomic', '_atomic', '_async'):
        if name.endswith(suffix):
            return suffix
    return None


def decorator_names(func):
    """Имена декораторов функции — с вызовом и без: `@atomic_operation("имя")` -> `atomic_operation`."""
    names = []
    for dec in func.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        name = dotted(target) or getattr(target, 'id', None)
        if name:
            names.append(name.split('.')[-1])
    return names


def module_functions(unit):
    """Функции уровня модуля (не методы классов)."""
    return [n for n in unit.tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
