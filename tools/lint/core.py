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
import tomllib
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: Области репозитория. Область — это не «папка», а ответ на вопрос «по каким правилам живёт этот файл».
AREA_SYNC = 'sync'                  # слой примитивов синхронизации: ему одному можно голые потоки
AREA_KERNEL = 'kernel'              # ядро
AREA_KERNEL_ACT_BODIES = 'kernel/acts/builtin'   # тела встроенных актов: единственная дверь наружу
AREA_MODULES = 'modules'            # модули
#: Либы модулей — `modules/<модуль>/lib/<либа>/` (ТЗ `TZ_kernel_lint_module_libs`; решение архитектора 19.10): наш код,
#: но не код модуля — самостоятельная библиотека (свой репозиторий, в модуль кладётся копия), которая ничего не знает
#: о системе. Доктрина системы на ней действует; правила об устройстве модуля и о сущностях системы — нет (они
#: срабатывали бы ложно на её собственных полях `_items` и классах `…Module`). Область — всё под `lib/` (вердикт
#: архитектора: `lib/**` целиком); вспомогательному коду модуля в `lib/` не место.
AREA_MODULE_LIBS = 'modules/lib'
AREA_TOOLS = 'tools'                # оснастка РАЗРАБОТКИ системы (не тулы агентов — те в modules/*/tools/)
AREA_TESTS = 'tests'                # тесты
AREA_LAUNCH = 'launch'              # точки входа процессов — до-ядерный код (канон 070 §2; вердикт при сдаче 1.11в)
#: Код внешней среды в модулях (ТЗ 1.11г §1 п.11): исполняется вне системы (в воркере), с ней — только актами.
#: Правила системы на нём не действуют; действуют правила внешней среды (`rules_external`). Не системная область.
AREA_EXTERNAL = 'external_environment'

#: Код самой системы: здесь действуют все запреты канона без скидок.
SYSTEM_AREAS = (AREA_SYNC, AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES, AREA_MODULE_LIBS, AREA_LAUNCH)
#: Код под `modules/`: модули и их либы — там, где разметка внешней среды и небезопасных модулей общая.
MODULE_AREAS = (AREA_MODULES, AREA_MODULE_LIBS)
#: Оснастка разработки. Вердикт архитектора (фаза 0, заход 01): `tools/` и `tests/` — не система;
#: им можно то, что системе нельзя (печать на экран, чтение переменных окружения).
DEV_AREAS = (AREA_TOOLS, AREA_TESTS)
#: Все области, где вообще живёт код репозитория.
ALL_AREAS = SYSTEM_AREAS + DEV_AREAS

#: Фикстуры правил (`tests/lint/<id>/bad.py`) — намеренно грязный код, данные тестов, а не код системы:
#: линтер по ним не ходит, иначе он вечно красный на собственных тестах.
FIXTURES_PREFIX = 'tests/lint/'
#: Разметка кода внешней среды: папка на любой глубине модуля, пометка файла в шапке, метки участка.
EXTERNAL_DIR = 'external_environment'
#: Папка либ модуля (навык `modules` §3): `modules/<модуль>/lib/<либа>/…` — область либ.
LIB_DIR = 'lib'
#: Папка тел актов модуля — `modules/<модуль>/acts/**` (навык `modules` §2, шаг 5 `init`; навык `acts` §8): дверь
#: модуля наружу, как `kernel/acts/builtin/` у ядра. Внешний мир в ней — норма; остальные правила модулей действуют.
ACTS_DIR = 'acts'
#: Служебные подпапки модуля для других модулей (`.safe_shell/`, `.gui/`, `.search/` …; навык `modules` §11) — код,
#: который потребитель загружает по пути. Линтер проходит и их: загрузка по пути разрешена именно потому, что
#: загружаемый файл сам под линтером (`rules_imports.DYNAMIC_IMPORT_BY_PATH`).
EXTERNAL_FILE_MARK = '# external-environment'
FRAGMENT_BEGIN = '# begin-external-environment-fragment'
FRAGMENT_END = '# end-external-environment-fragment'
#: Папки, которых нет в обходе никогда.
SKIP_DIRS = {'.git', '__pycache__', 'node_modules', '.venv'}

#: Небезопасные модули (ТЗ 1.13 §1 п.10): папка `unsafe_*` / `*_unsafe` под `modules/`. При разрешённой настройке
#: `modules_allow_unsafe` (флаг `--allow-unsafe-modules` либо ключ в `global_settings.toml` корня) правила внешней
#: среды на них молчат — пользователь, которому безопасность актов не нужна, работает с внешней средой напрямую;
#: остальные правила системы действуют. Без разрешения проверяется всё.
UNSAFE_PREFIX = 'unsafe_'
UNSAFE_SUFFIX = '_unsafe'
GLOBAL_SETTINGS_FILE = 'global_settings.toml'
UNSAFE_SETTING = 'modules_allow_unsafe'
_allow_unsafe = [False]


def allow_unsafe_modules(flag):
    """Включить/выключить освобождение небезопасных модулей от правил внешней среды (на прогон)."""
    _allow_unsafe[0] = bool(flag)


def unsafe_modules_allowed():
    return _allow_unsafe[0]


def read_unsafe_setting(root):
    """Ключ `modules_allow_unsafe` из `global_settings.toml` корня репозитория; файла или ключа нет — False."""
    path = os.path.join(root, GLOBAL_SETTINGS_FILE)
    if not os.path.isfile(path):
        return False
    with open(path, 'rb') as f:
        return bool(tomllib.load(f).get(UNSAFE_SETTING, False))


#: Тела актов модуля (навык `modules` §3: `acts/` — тела актов внешнего взаимодействия; концепт 041 правило 1, навык
#: `acts` §8 п.1 — тело акта общается с аргументами, карантином и внешней средой): под `modules/<модуль>/acts/` правила
#: внешней среды молчат, как у тел встроенных актов ядра; остальные правила модуля действуют
#: (ТЗ `TZ_tools_lint_module_act_bodies`).
ACTS_DIR = 'acts'


def is_module_act_body_rel(rel):
    """Файл лежит под папкой тел актов модуля (`modules/<модуль>/acts/…`)."""
    parts = rel.split('/')
    return len(parts) >= 4 and parts[0] == AREA_MODULES and parts[2] == ACTS_DIR


def is_unsafe_module_rel(rel):
    """Файл лежит в папке небезопасного модуля (`modules/unsafe_*/…` или `modules/*_unsafe/…`)."""
    parts = rel.split('/')
    if len(parts) < 3 or parts[0] != AREA_MODULES:
        return False
    folder = parts[1].casefold()
    return folder.startswith(UNSAFE_PREFIX) or folder.endswith(UNSAFE_SUFFIX)


#: Уровни правила. `error` — нарушение канона: прогон красный. `hint` — подсказка: место подозрительное, но
#: однозначно запретить его нельзя (вердикт архитектора В6 к ТЗ 2.6: «в однозначных местах — «не делай так», в
#: подозрительных — предупреждение»); подсказка печатается, код возврата её не считает. Подсказок мало по построению:
#: предупреждение, которое можно проигнорировать, будет проигнорировано, — поэтому подсказка допустима только там,
#: где у правила нет формы без ложных срабатываний, и каждая подсказка называет, что вместо неё.
LEVEL_ERROR = 'error'
LEVEL_HINT = 'hint'
LEVELS = (LEVEL_ERROR, LEVEL_HINT)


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
        level = 'подсказка ' if self.rule.level == LEVEL_HINT else ''
        return f'{self.rel}:{self.line}:{self.col}: {level}[{self.rule.id}] {self.rule.message}{detail} — {self.rule.source}'


class Rule:
    """Правило линтера как запись данных.

    `id` — короткое имя (оно же имя папки фикстур `tests/lint/<id>/`);
    `source` — дословный адрес канона, который правило принуждает;
    `scope` — области, где правило действует;
    `check` — функция «разобранный файл → список нарушений»;
    `message` — текст диагностики;
    `level` — `LEVEL_ERROR` (по умолчанию) либо `LEVEL_HINT` (подсказка, прогон не красит).
    """

    def __init__(self, id, source, scope, message, check, *, external=False, world=False, level=LEVEL_ERROR):
        if level not in LEVELS:
            raise ValueError(f'уровень правила «{id}» — одно из {LEVELS}, получено {level!r}')
        self.id = id
        self.level = level
        self.source = source
        self.scope = tuple(scope)
        self.message = message
        self.check = check
        #: Правило внешней среды: на небезопасном модуле при разрешении молчит (ТЗ 1.13 §1 п.10) и в телах актов
        #: модуля — всегда (ТЗ `TZ_tools_lint_module_act_bodies`).
        self.world = world
        #: Правило о внешней среде: действует и внутри участков внешней среды (правила системы там молчат).
        self.external = external

    def applies_to(self, unit):
        if self.world and (getattr(unit, 'unsafe', False) or getattr(unit, 'module_act_body', False)):
            return False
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
        self.fragments, self.fragment_errors = scan_fragments(self.lines) if area in MODULE_AREAS else ((), ())
        self.unsafe = area in MODULE_AREAS and unsafe_modules_allowed() and is_unsafe_module_rel(rel)
        self.module_act_body = area == AREA_MODULES and is_module_act_body_rel(rel)

    @property
    def root(self):
        """Корень репозитория файла: путь минус относительный путь (у фикстур с подставным путём — корень системы)."""
        path = os.path.abspath(self.path).replace(os.sep, '/')
        if path.endswith('/' + self.rel):
            return path[:-len(self.rel) - 1]
        return ROOT

    @property
    def dotted(self):
        """Точечное имя модуля Питона по относительному пути (`modules/demo/state.py` → `modules.demo.state`)."""
        name = self.rel[:-3].replace('/', '.')
        return name[:-len('.__init__')] if name.endswith('.__init__') else name

    def in_fragment(self, line):
        return any(begin <= line <= end for begin, end in self.fragments)

    @property
    def is_agent_example(self):
        """Marked TyphonHeavy source shipped as skill or role content."""
        parts = self.rel.split('/')
        if len(parts) < 4 or parts[0] != AREA_MODULES or parts[2] not in ('.skills', '.roles'):
            return False
        header = self.lines[:5]
        if header and header[0].startswith('#!'):
            header = header[1:]
        return (self.rel.endswith('.py') and len(header) >= 3
                and header[0].startswith('# SPDX-License-Identifier:')
                and header[1].startswith('# Copyright')
                and header[2] == '# example code')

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

    @property
    def lib_name(self):
        """Имя пакета либы модуля (`modules/demo/lib/demolib/core.py` → `demolib`); `None` — файл не в пакете либы
        (вне `lib/` или прямо в нём)."""
        parts = self.rel.split('/')
        return parts[3] if is_module_lib_rel(self.rel) and len(parts) >= 5 else None


def scan_fragments(lines):
    """Участки внешней среды: пары меток (строка начала, строка конца) и ошибки разметки (строка, текст)."""
    fragments, errors = [], []
    begin = None
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if text.startswith(FRAGMENT_BEGIN):
            if begin is not None:
                errors.append((begin, 'участок не закрыт до следующего начала (вложенных участков нет)'))
            begin = number
        elif text.startswith(FRAGMENT_END):
            if begin is None:
                errors.append((number, 'конец участка без начала'))
            else:
                fragments.append((begin, number))
                begin = None
    if begin is not None:
        errors.append((begin, 'участок не закрыт до конца файла'))
    return tuple(fragments), tuple(errors)


def has_external_mark(lines):
    """Пометка файла внешней среды — строкой среди комментариев шапки (до первого кода)."""
    for line in lines:
        text = line.strip()
        if not text:
            continue
        if not text.startswith('#'):
            return False
        if text == EXTERNAL_FILE_MARK:
            return True
    return False


def is_external_rel(rel):
    """Файл модуля лежит в папке внешней среды (на любой глубине)."""
    parts = rel.split('/')
    return parts[0] == AREA_MODULES and EXTERNAL_DIR in parts[:-1]


def is_module_act_body_rel(rel):
    """Файл лежит в папке тел актов модуля: `modules/<модуль>/acts/**`."""
    parts = rel.split('/')
    return len(parts) >= 4 and parts[0] == AREA_MODULES and parts[2] == ACTS_DIR


def is_module_lib_rel(rel):
    """Файл лежит в папке либ модуля: `modules/<модуль>/lib/**` (вердикт архитектора: вся папка, не только пакеты)."""
    parts = rel.split('/')
    return len(parts) >= 4 and parts[0] == AREA_MODULES and parts[2] == LIB_DIR


def area_of(rel):
    """Область файла по его пути от корня репозитория; `None` — файл вне областей кода."""
    if rel.startswith(FIXTURES_PREFIX):
        return None
    if rel.startswith('kernel/acts/builtin/'):
        return AREA_KERNEL_ACT_BODIES
    if is_module_lib_rel(rel):
        return AREA_MODULE_LIBS
    top = rel.split('/')[0]
    return top if top in (AREA_SYNC, AREA_KERNEL, AREA_MODULES, AREA_TOOLS, AREA_TESTS, AREA_LAUNCH) else None


def collect(root=ROOT, scope=None):
    """Собрать и разобрать файлы кода; `scope` — имя области или `None` (все области)."""
    units = []
    for dirpath, dirnames, filenames in os.walk(root):
        inside_module = os.path.relpath(dirpath, root).replace(os.sep, '/').split('/')[0] == AREA_MODULES
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and (not d.startswith('.') or (inside_module and dirpath != root))]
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
    if area in MODULE_AREAS and (is_external_rel(rel) or has_external_mark(text.splitlines())):
        area = AREA_EXTERNAL
    return FileUnit(path, rel, area, text, ast.parse(text, filename=rel))


def check_units(units, rules):
    """Применить правила к файлам; порядок — по `id` правила, затем по пути."""
    found = []
    for rule in sorted(rules, key=lambda r: r.id):
        for unit in units:
            if rule.applies_to(unit):
                violations = rule.check(unit)
                if unit.fragments and not rule.external:
                    # Участок внешней среды — код вне системы: правила системы на нём молчат.
                    violations = [v for v in violations if not unit.in_fragment(v.line)]
                found.extend(violations)
    return found


def own_nodes(func):
    """Узлы тела функции БЕЗ вложенных функций и лямбд: их тела исполняются не здесь и не сейчас."""
    stack = list(func.body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue                      # вложенная функция прямо в теле: её тело — тоже не здесь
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


def import_nodes(tree):
    """Узлы импорта файла с полными именами: `[(узел, [имя, …])]`. `import a.b` → `a.b`; `from m import x` → `m` и
    `m.x` (имя может быть подмодулем: `from kernel import system_acts` — это `kernel.system_acts`). Относительные
    импорты — свои, пакетные, сюда не входят."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.append((node, [alias.name for alias in node.names]))
        elif isinstance(node, ast.ImportFrom) and not node.level:
            base = node.module or ''
            found.append((node, [base] + [f'{base}.{alias.name}' for alias in node.names if alias.name != '*']))
    return found


def is_under(name, prefix):
    """Имя модуля равно префиксу или лежит под ним: `kernel.acts.x` под `kernel.acts`, а `kernel.actsy` — нет."""
    return name == prefix or name.startswith(prefix + '.')
