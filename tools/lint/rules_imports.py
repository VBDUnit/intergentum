# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер импортов и вызовов вне разрешённых мест (навык `linters` §5.2).

Три запрета канона, которые видны по тексту программы: многопоточность мимо слоя примитивов, внешний
мир мимо актов, сторонние пакеты. Исключения — только названные каноном и оформленные областью:
`sync/` (сам слой примитивов), `kernel/acts/builtin/` (тела встроенных актов — единственная дверь
наружу), `modules/<модуль>/acts/` (тела актов модуля — его дверь наружу, навык `modules` §2), `tools/` и `tests/` (оснастка разработки: вердикт архитектора фазы 0, заход 01).
"""
import ast
import os
import sys

from tools import own_libs
from tools.lint import outside_world_whitelist as whitelist
from tools.lint.core import (
    AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_LAUNCH, AREA_MODULE_LIBS, AREA_MODULES, AREA_SYNC, AREA_TESTS, ALL_AREAS,
    ROOT, SYSTEM_AREAS,
    Rule, Violation, dotted, import_nodes, is_module_act_body_rel, is_under,
)

#: Области, где код системы живёт по полным правилам: без голых потоков и без двери наружу мимо актов.
NO_THREADS_AREAS = (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES, AREA_MODULE_LIBS, AREA_LAUNCH)
#: Где запрещён внешний мир напрямую: всё, кроме тел встроенных актов, слоя примитивов и точек входа процессов
#: (`launch/` — до-ядерный код: актов ещё нет, канон 070 §2 шаг 3).
NO_WORLD_AREAS = (AREA_KERNEL, AREA_MODULES, AREA_MODULE_LIBS)
#: Где чужие текстовые форматы (`json`, `base64`) запрещены вне границы чужого протокола: вся система, кроме либ
#: модулей — либы реализуют внешние форматы (документы, 3D, архивы; часть из них JSON-подобные) и вшивают ресурсы
#: (шрифты) в base64; запрет плашки п.5 на это не распространяется (ТЗ `TZ_kernel_lint_module_libs` §2, вердикт
#: архитектора 19.10). Либа, заведшая JSON своим внутренним форматом обмена, — дело ревью, не правила.
FOREIGN_FORMAT_AREAS = tuple(area for area in SYSTEM_AREAS if area != AREA_MODULE_LIBS)

#: Поточная тропа подтверждений мирового лока — единственное узаконенное исключение правила о голых
#: примитивах (`006` §«поточная тропа»: «Ревьюерам и линтерам: НЕ "чинить"»). Служебные рамки
#: подтверждений обрабатываются в потоке читателя канала, минуя луп, потому что луп инициатора в этот
#: момент заморожен намеренно и подтверждение через него не доехало бы никогда. Вердикт архитектора
#: (фаза 0, заход 02): реализация тропы живёт ТОЛЬКО в этом файле, исключение — область «этот файл».
#: Файла ещё нет: он появится в заходе 1.14 (`040` §5б).
WORLD_LOCK_ACK_THREAD = 'kernel/world_lock/ack_thread.py'
#: Голые примитивы многопоточности: поток, стартовавший мимо обёрток слоя, несёт пустой контекст —
#: белый список ядра видит «чистые» флаги, а ActionFrame не знает вызывающего.
BARE_THREAD_MODULES = ('threading', 'concurrent.futures', 'multiprocessing')
BARE_THREAD_CALLS = (
    'asyncio.Lock', 'asyncio.Event', 'asyncio.Semaphore', 'asyncio.Queue', 'asyncio.Condition',
    'asyncio.to_thread', 'loop.run_in_executor', 'threading.Thread', 'threading.Lock',
)
#: Модули внешнего мира: импорт в областях `kernel`/`modules` запрещён целиком — узел импорта за псевдонимом
#: не спрячешь (второе ревью, A-05). `datetime` остаётся (типы времени — не часы), `os` — только ради чистых
#: строковых функций `os.path` (ниже).
WORLD_MODULES = frozenset((
    'time', 'socket', 'subprocess', 'shutil', 'pathlib', 'platform', 'locale', 'uuid', 'secrets', 'random',
    'tempfile', 'glob', 'mmap', 'fcntl', 'msvcrt', 'select', 'signal', 'http', 'urllib', 'ssl', 'sqlite3', 'ctypes',
    'asyncio.subprocess',
))
#: Чистые подмодули модулей внешнего мира — разбор строк без обращения к миру (решение владельца 03.11):
#: `urllib.parse` (разбор и сборка адресов, `quote`/`unquote`); `urllib` целиком и `urllib.request` — по-прежнему
#: внешний мир.
PURE_WORLD_SUBMODULES = ('urllib.parse',)
#: Из `os` — только чистые строковые функции путей (без обращения к диску и к процессу); `normcase` тоже знание о
#: платформе — его даёт акт `sys.platform` (вердикт по A-06).
OS_PURE = frozenset((
    'os.sep', 'os.altsep', 'os.pathsep', 'os.linesep', 'os.path', 'os.path.sep', 'os.path.join', 'os.path.normpath',
    'os.path.isabs', 'os.path.split', 'os.path.splitext', 'os.path.basename', 'os.path.dirname',
    'os.path.commonpath', 'os.path.relpath',
))
#: Потоки процесса — тоже внешний мир (концепт 041). Дубль агонии ERROR/CRITICAL в stderr — единственная
#: тропа, которой ядро сообщает о баге самих актов (вердикт архитектора по A-01); там же — прямая запись boot-лога,
#: пока менеджера актов нет (вердикт по A-02). Оба места — белый список канона (правит архитектор).
PROCESS_STREAMS = ('sys.stdin', 'sys.stdout', 'sys.stderr')
#: Факты процесса и платформы — тоже внешний мир: их дают акты `sys.*` (ТЗ 1.15ж, пакет 4.9: X-23).
PROCESS_FACTS = ('sys.argv', 'sys.orig_argv', 'sys.executable', 'sys.platform')
#: Места мимо актов — поимённо, файл и функция (`tools/lint/outside_world_whitelist.py`, ТЗ 1.15ж, пакет 6.3): сторона
#: без ядра (канал на дескрипторах, исполнитель воркера, источник тела в файле), ожидание данных в трубе, дубль
#: агонии и boot-лог до старта актов, поставщик мира слоя примитивов. Категорий и файлов целиком в списке нет
#: (кроме поставщика мира слоя).
#: Внешняя среда: файл, сеть, процесс, время, окружение, случайность. Всё это — акты менеджера актов.
WORLD_PREFIXES = (
    'os.environ', 'os.listdir', 'os.remove', 'os.rename', 'os.mkdir', 'os.makedirs', 'os.stat',
    'os.getenv', 'os.putenv', 'os.system', 'shutil.', 'socket.', 'subprocess.', 'urllib.',
    'time.time', 'time.sleep', 'time.monotonic', 'datetime.now', 'datetime.utcnow',
    'datetime.datetime.now', 'datetime.datetime.utcnow', 'random.', 'secrets.',
    # Дыры, найденные ревью (ТЗ 1.15ж, пакет 4.9: X-23): «сегодня» — те же часы; процессы и сеть цикла событий;
    # открытие файла мимо встроенной `open`.
    'datetime.date.today', 'datetime.datetime.today', 'date.today', 'datetime.today',
    'asyncio.create_subprocess_exec', 'asyncio.create_subprocess_shell', 'asyncio.open_connection',
    'asyncio.start_server', 'asyncio.open_unix_connection', 'asyncio.start_unix_server',
    'io.open', 'codecs.open', 'builtins.open',
)
#: Встроенные функции-двери наружу.
WORLD_BUILTINS = ('open', 'input', 'eval', 'exec')
#: Сериализация, которой в системе не существует: своя бинарная (078) и только она.
#: `base64` здесь НЕТ — он живёт в таблице границы чужого протокола ниже (вердикт архитектора: на чужой
#: границе он неизбежен ровно там же, где `json`, а внутри системы запрещён так же строго).
FORBIDDEN_SERIALIZERS = ('pickle', 'marshal', 'shelve')
#: Пакеты самого репозитория: импорт из них не сторонний.
REPO_PACKAGES = frozenset(('sync', 'kernel', 'modules', 'tools', 'tests', 'launch'))
#: Модули, которые рождает строка запуска НАШЕГО воркера, а не пакет на диске: им место только в служебных подпапках
#: модулей (`modules/<модуль>/.<папка>/`), чей код воркер и исполняет. `provider_settings` — настройки модулей-поставщиков
#: воркеру при старте (арх safe_shell §0.5, арх typhon_heavy II.4.7, v26.113; ставит `modules/safe_shell/host.py`,
#: `PROVIDER_PRELUDE`).
WORKER_MODULES = frozenset(('provider_settings',))

#: ГРАНИЦА ЧУЖОГО ПРОТОКОЛА — единственные места, где легальны `json` и `base64`: их требует не мы, а
#: чужая сторона. Вердикт архитектора (фаза 0, заход 02): таблица по ПОДПАПКАМ, не по модулям, и каждая
#: строка — с адресом канона, где этот чужой протокол назван. Строка добавляется заходом модуля и
#: попадает в отчёт; пустая таблица означает запрет везде, и это нормальное состояние до появления кода.
PROTOCOL_BOUNDARY_AREAS = (
    ('modules/gui/acts/input_protocol/',
     'architecture_module_gui §10 (согласованное расширение: JSON приветствия локального источника ввода)'),
    ('modules/inference/providers/',
     'architecture_module_inference §8 (стрим провайдера: SSE/NDJSON) и §10 (акты провайдеров)'),
    ('modules/mcp_tools/',
     'architecture_module_mcp_tools §2 (конфиги чужих MCP-серверов: все форматы индустрии, корневой JSON)'),
    ('modules/mcp_server/',
     'architecture_module_mcp_server §5 (конверт JSON-RPC: разбор запроса и заворачивание ответа)'),
    # modules/recognizer/<подпапка парсеров колей>/ — JSON-колея вызовов тулов от модели
    # (architecture_module_recognizer §3, класс JsonFormat). Подпапка назовётся при заходе модуля;
    # до тех пор строки нет, то есть `json` запрещён и там — намеренно.
)

SRC_006 = 'architecture_006_sync_primitives §6а (голые примитивы запрещены — линтер бьёт по импортам)'
SRC_041 = 'concept_041_external_acts / discipline_plate п.6 (внешний мир — только актами)'
SRC_060_TASKS = 'architecture_060_modules §«Фоновые задачи» (задачи модуля — только дверью контекста; голый spawn_task запрещён)'
SRC_060 = 'architecture_060_modules §«зависимости» (сторонних пакетов не бывает)'
SRC_080_TASKS = 'architecture_080_errors §2 п.2 (фоновые задачи без ожидающего — с докладом о падении) / ТЗ 1.15ж пакет 3.1'
SRC_006_WAIT_FOR = ('architecture_006_sync_primitives §2 (Правило 3: ожидание — квант и предикат актуальности) / '
                    'вердикт 5.1 ТЗ 1.15ж (дедлайн-момент в квантовом цикле; узаконивания wait_for нет) / ТЗ 1.15и §2.1')
SRC_078 = 'discipline_plate п.5 (сериализация одна, своя, бинарная — 078)'
SRC_TESTS_WORLD = ('general-coding §13.3 п.3 (внешний мир и в тестах только через акты) / discipline_plate п.6 / '
                   'ТЗ 1.15ж пакет 6.20')
SRC_PLATE_8 = 'discipline_plate п.8 (оповещения ядра вместо print/логов; логгера в системе нет)'
SRC_LICENSE = 'CLAUDE.md «Перед сдачей» + tools/license_header.toml'
SRC_LAUNCH_READS = 'architecture_070_lifecycle §2 п.3 (запись сборки: чтения мимо актов — поимённо)'


def _imports(tree):
    """Пары (узел, корневое имя) для всех импортов файла; относительные импорты — свои."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node, alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node, node.module or ''


def _calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield node


def _check_bare_threads(unit):
    if unit.rel == WORLD_LOCK_ACK_THREAD:
        return []          # узаконенное исключение канона; все остальные запреты на файле действуют
    out = []
    for node, name in _imports(unit.tree):
        if name.split('.')[0] in BARE_THREAD_MODULES or name in BARE_THREAD_MODULES:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_THREADS, f'import {name}'))
    for node in _calls(unit.tree):
        full = dotted(node.func)
        if full and (full in BARE_THREAD_CALLS or full.startswith(BARE_THREAD_MODULES)):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_THREADS, full))
        if full and full.endswith('.run_in_executor'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_THREADS, full))
    return out


#: Голая постановка задачи слоя в модулях: импорт `sync.tasks.spawn_task` и вызов `spawn_task(...)` по любому имени.
BARE_TASK_NAMES = ('spawn_task', 'schedule_task')


def _check_module_bare_task(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == 'sync.tasks':
            for alias in node.names:
                if alias.name in BARE_TASK_NAMES:
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_MODULE_BARE_TASK,
                                         f'from sync.tasks import {alias.name}'))
    for node in _calls(unit.tree):
        full = dotted(node.func) or (node.func.id if isinstance(node.func, ast.Name) else None)
        if full and full.split('.')[-1] in BARE_TASK_NAMES and not full.startswith('ctx.'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_MODULE_BARE_TASK, full))
    return out


#: Голую постановку слоя в ядре держит только дверь задач (пакет 3.1 ТЗ 1.15ж).
KERNEL_TASK_DOOR = 'kernel/tasks.py'


def _check_kernel_bare_task(unit):
    if unit.rel == KERNEL_TASK_DOOR:
        return []
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == 'sync.tasks':
            for alias in node.names:
                if alias.name in BARE_TASK_NAMES:
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_BARE_TASK,
                                         f'from sync.tasks import {alias.name}'))
    return out


def _check_no_asyncio_wait_for(unit):
    """`asyncio.wait_for` в коде системы: импорт имени из `asyncio` и вызов через модуль под любым псевдонимом.
    Слой `sync/` и оснастка тестов в области правила не входят."""
    aliases = {'asyncio'}
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Import):
            aliases.update(alias.asname for alias in node.names if alias.name == 'asyncio' and alias.asname)
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == 'asyncio':
            if any(alias.name == 'wait_for' for alias in node.names):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_WAIT_FOR,
                                     'from asyncio import wait_for'))
    for node in _calls(unit.tree):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == 'wait_for' and isinstance(func.value, ast.Name) \
                and func.value.id in aliases:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_WAIT_FOR, f'{func.value.id}.wait_for'))
    return out


def _is_pure_submodule(name):
    return any(name == pure or name.startswith(pure + '.') for pure in PURE_WORLD_SUBMODULES)


def _is_world_module(name):
    if _is_pure_submodule(name):
        return False
    root = name.split('.')[0]
    return root in WORLD_MODULES or name in WORLD_MODULES


def _check_outside_world(unit):
    """Четыре слоя одного запрета: импорт модуля внешнего мира; `os` вне чистых функций путей; вызовы-двери и
    встроенные `open`/`input`; потоки процесса. Исключений в диагностике нет — всё внешнее идёт актами; сторона без
    ядра и прочие места мимо актов — только поимённым белым списком (функция, не файл; `outside_world_whitelist`).
    Тела актов модуля (`modules/<модуль>/acts/**`) — сами акты: внешний мир в них и есть их работа."""
    if is_module_act_body_rel(unit.rel):
        return []
    out = []
    for node, name in _imports(unit.tree):
        if _is_world_module(name):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, f'import {name}'))
        elif isinstance(node, ast.ImportFrom) and (name == 'os' or name.startswith('os.')):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, f'from {name} import …'))
    for node in _calls(unit.tree):
        full = dotted(node.func)
        if full and full.startswith(WORLD_PREFIXES) and not _is_pure_submodule(full):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, full))
        elif isinstance(node.func, ast.Name) and node.func.id in WORLD_BUILTINS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, node.func.id + '()'))
        elif _is_getattr_of_os(node):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD,
                                 f"getattr(os, {node.args[1].value!r})"))
    seen = set()
    for node in ast.walk(unit.tree):
        if not isinstance(node, ast.Attribute):
            continue
        full = dotted(node)
        if not full:
            continue
        if full.startswith('os.') and not full.startswith('os.path.') and full not in OS_PURE:
            key = (node.lineno, node.col_offset)
            if key not in seen:
                seen.add(key)
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, full))
        elif full.startswith('os.path.') and full not in OS_PURE and full.count('.') == 2:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, full))
        elif full in PROCESS_STREAMS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, full))
        elif full in PROCESS_FACTS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORLD, full))
    owners = function_spans(unit.tree)
    return [violation for violation in out if not whitelist.allowed(unit.rel, owner_of(owners, violation.line))]


def function_spans(tree):
    """Функции файла с полными именами внутри файла (`Класс.метод`) и строками начала и конца."""
    spans = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                if not isinstance(child, ast.ClassDef):
                    spans.append((child.lineno, child.end_lineno, name))
                walk(child, name + '.')
            else:
                walk(child, prefix)
    walk(tree, '')
    return spans


def owner_of(spans, line):
    """Самая внутренняя функция, содержащая строку, либо `<module>` — уровень файла."""
    best = None
    for start, end, name in spans:
        if start <= line <= end and (best is None or start > best[0]):
            best = (start, name)
    return best[1] if best is not None else '<module>'


def _is_getattr_of_os(node):
    """`getattr(os, 'имя')` — тот же атрибут `os.имя`, спрятанный строкой; чистые функции путей — можно."""
    return (isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name) and node.args[0].id == 'os'
            and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)
            and f'os.{node.args[1].value}' not in OS_PURE)


#: Динамический импорт обходит любой запрет по имени модуля. Единственное место, где он нужен ядру, — ленивая
#: выдача собственных имён пакета `kernel.acts` (PEP 562, разрыв цикла импортов); тела актов — своя область.
#: Второе — ленивый импорт функции задачи в исполнителе воркера по пути (арх 045 §2 «Функция задачи едет путём»;
#: концепт 041 «Ключевые правила», п.1): задача едет путём, модуль импортируется по имени. Исполнителю разрешена
#: ОДНА функция (`DYNAMIC_IMPORT_FUNCTIONS`), а не файл целиком: в любой другой функции исполнителя и на уровне
#: файла вызов `importlib.import_module` / `__import__` и обращение к ним — нарушение.
DYNAMIC_IMPORT_FILES = ('kernel/acts/__init__.py', 'kernel/modules/loader.py')
DYNAMIC_IMPORT_FUNCTIONS = {'kernel/workers/executor.py': ('resolve_callable',)}
DYNAMIC_IMPORT_CALLS = ('importlib.import_module', '__import__', 'importlib.util.module_from_spec',
                        'importlib.util.spec_from_file_location')
#: Загрузка кода по ПУТИ в модулях и их либах (решение архитектора 20.10; навык `modules` §11: потребитель волен
#: импортировать и исполнять код служебных подпапок других модулей — команды `.safe_shell/`, просмотрщики `.gui/`,
#: провайдеры `.search/`). Обхода запретов здесь нет: загружаемый файл лежит в папке модуля и сам проходит линтер (он
#: идёт и по служебным подпапкам, `core.collect`). Загрузка по ИМЕНИ (`import_module`, `__import__`) — по-прежнему
#: обход и по-прежнему нарушение; `import importlib` целиком — тоже: нужен только `importlib.util`.
DYNAMIC_IMPORT_BY_PATH = ('importlib.util.module_from_spec', 'importlib.util.spec_from_file_location')
DYNAMIC_IMPORT_BY_PATH_MODULE = 'importlib.util'
DYNAMIC_IMPORT_BY_PATH_AREAS = (AREA_MODULES, AREA_MODULE_LIBS)


def _check_dynamic_import_in_functions(unit, allowed_functions):
    """Файл, которому динамический импорт разрешён только в названных функциях: `import importlib` сам по себе
    безвреден; нарушение — любое обращение к `importlib.import_module` и родне (вызов, псевдоним, значение) вне этих
    функций и импорт имён `importlib` голыми (`from importlib import import_module` прячет вызов за именем)."""
    out = []
    owners = function_spans(unit.tree)
    for node, name in _imports(unit.tree):
        if isinstance(node, ast.ImportFrom) and name.split('.')[0] == 'importlib':
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DYNAMIC_IMPORT, f'from {name} import …'))
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Attribute):
            full = dotted(node)
        elif isinstance(node, ast.Name) and node.id == '__import__':
            full = node.id
        else:
            continue
        if full in DYNAMIC_IMPORT_CALLS and owner_of(owners, node.lineno) not in allowed_functions:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DYNAMIC_IMPORT,
                                 f'{full} вне {", ".join(allowed_functions)}'))
    return out


def _check_dynamic_import(unit):
    if unit.rel in DYNAMIC_IMPORT_FILES:
        return []
    if unit.rel in DYNAMIC_IMPORT_FUNCTIONS:
        return _check_dynamic_import_in_functions(unit, DYNAMIC_IMPORT_FUNCTIONS[unit.rel])
    by_path = unit.area in DYNAMIC_IMPORT_BY_PATH_AREAS
    out = []
    for node, name in _imports(unit.tree):
        if name.split('.')[0] == 'importlib':
            if by_path and isinstance(node, ast.Import) and name == DYNAMIC_IMPORT_BY_PATH_MODULE:
                continue
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DYNAMIC_IMPORT, f'import {name}'))
    for node in _calls(unit.tree):
        full = dotted(node.func) or (node.func.id if isinstance(node.func, ast.Name) else None)
        if full in DYNAMIC_IMPORT_CALLS and not (by_path and full in DYNAMIC_IMPORT_BY_PATH):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DYNAMIC_IMPORT, full))
    return out


#: Тела встроенных актов зовутся только конвейером менеджера актов: импорт пакета тел вне `kernel/acts/` — вызов
#: тела напрямую (без границы типов, событий, карантина). Имена актов — `kernel/acts/names.py`.
ACT_BODIES_PACKAGE = 'kernel.acts.builtin'
ACT_BODIES_IMPORTERS = 'kernel/acts/'


def _check_act_body_import(unit):
    if unit.rel.startswith(ACT_BODIES_IMPORTERS):
        return []
    out = []
    for node, name in _imports(unit.tree):
        if name == ACT_BODIES_PACKAGE or name.startswith(ACT_BODIES_PACKAGE + '.'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_ACT_BODY_IMPORT, f'import {name}'))
    return out


#: Либы ядра — чистые утилиты для кода ядра; модулям их напрямую звать нельзя, дверь — `kernel_*_atomic` (арх 040 §6.3).
KERNEL_LIB_PACKAGE = 'kernel.lib'


def _check_kernel_lib_from_modules(unit):
    out = []
    for node, name in _imports(unit.tree):
        if name == KERNEL_LIB_PACKAGE or name.startswith(KERNEL_LIB_PACKAGE + '.'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_LIB_FROM_MODULES, f'import {name}'))
        elif name == 'kernel' and isinstance(node, ast.ImportFrom) and any(a.name == 'lib' for a in node.names):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_LIB_FROM_MODULES, 'from kernel import lib'))
    return out


#: Сырые двери меты — запись владельцев «как в записи» мимо правила владения (ТЗ 1.15ж, пакет 6.13; арх 011 §3).
META_RAW_DOORS = frozenset(('restore_pairs_raw', 'apply_raw', 'initialize_raw', 'all_pairs_raw',
                            'held_keys_raw', 'all_value_pairs_raw', 'apply_to_store', '_copy_from', '_restore_chunk_id',
                            '_value_entries_raw'))


def _check_meta_raw_doors(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, 'attr', None) or getattr(node.func, 'id', '')
            if (name in ('TextChunk', 'BinaryChunk', 'DetachedBinaryChunk', 'kernel_copy_chunk_atomic')
                    or name.startswith('kernel_create_binary_chunk_')) and any(
                    keyword.arg == 'identifier' for keyword in node.keywords):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_META_RAW_IN_MODULES,
                                     name + '(identifier=…)'))
        if isinstance(node, ast.Attribute) and node.attr in META_RAW_DOORS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_META_RAW_IN_MODULES, node.attr))
    return out


def _check_kernel_scope_outside_kernel(unit):
    out = []
    for node in ast.walk(unit.tree):
        name = node.id if isinstance(node, ast.Name) else (node.attr if isinstance(node, ast.Attribute) else None)
        if name == 'acting_as_kernel_scope':
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_SCOPE_OUTSIDE_KERNEL, name))
        elif isinstance(node, ast.ImportFrom) and any(alias.name == 'acting_as_kernel_scope' for alias in node.names):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_SCOPE_OUTSIDE_KERNEL,
                                 'import acting_as_kernel_scope'))
    return out


def _repository_root(unit):
    """Корень дерева, которому принадлежит файл: путь файла без его относительного пути."""
    path = os.path.normpath(unit.path)
    rel = os.path.normpath(unit.rel)
    return path[:-len(rel)] if path.endswith(rel) else ROOT


def in_service_folder(rel):
    """Файл лежит в служебной подпапке модуля (`modules/<модуль>/.<папка>/…`) — код для чужого процесса."""
    parts = rel.replace('\\', '/').split('/')
    return len(parts) > 3 and parts[0] == 'modules' and parts[2].startswith('.')


def _check_third_party(unit):
    """Своя библиотека (папка `modules/<модуль>/lib/<имя>/` с паспортом `LIB.toml`) — не сторонний импорт и по
    короткому имени: служебные подпапки модулей исполняются в чужих процессах, где она лежит в пути импорта (решение
    владельца 27.10; признак — `tools/own_libs.py`). Чужая — нарушение, кроме перечня разрешённых владельцем."""
    if unit.is_agent_example:
        # TyphonHeavy resolves module names against the packages in the actual run_python call.
        return []
    out = []
    stdlib = set(sys.stdlib_module_names)
    root_dir = None
    for node, name in _imports(unit.tree):
        root = name.split('.')[0]
        if root == unit.lib_name:
            continue                      # либа по своему абсолютному имени — диагноз даёт lib_self_contained
        if not root or root in stdlib or root in REPO_PACKAGES:
            continue
        if root in WORKER_MODULES and in_service_folder(unit.rel):
            continue
        root_dir = root_dir or _repository_root(unit)
        if own_libs.import_allowed(root_dir, root):
            continue
        out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_THIRD_PARTY, root))
    return out


def _check_forbidden_serializers(unit):
    out = []
    for node, name in _imports(unit.tree):
        if name.split('.')[0] in FORBIDDEN_SERIALIZERS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SERIALIZER, name))
    return out


#: Второе узаконенное место для `base64` — не чужой протокол, а алфавит идентификатора: кастомный хвост
#: id хранится в base64url без `=` (арх 005 «Кастомный хвост», v26.53-cw; вердикт архитектора по ревизии
#: захода 1.2). Только этот файл; JSON здесь по-прежнему запрещён.
BASE64_IDENTIFIER_FILES = (
    ('kernel/entities/identifiers.py', 'architecture_005_primitives «Кастомный хвост идентификатора» (base64url в хвосте)'),
    # Текстовый протокол транспорта — граница с ЧУЖОЙ программой: бинарный чанк до порога едет data-URI
    # (RFC 2397, base64) — там он неизбежен; внутри системы байты по-прежнему байтами (концепт 075: «бинарный чанк
    # замещается заглушкой … либо, до настраиваемого порога, data-URI»).
    ('kernel/transport/text_protocol.py', 'concept_075_stdio_protocol (текстовый протокол: data-URI бинарного чанка для чужой программы)'),
    # Кодеки base-N ядра: единственное место системы, где модули получают base-N, — двери ядра поверх этой либы.
    ('kernel/lib/base_codecs.py', 'architecture_040_kernel §6.3 «Кодеки base-N» (утилита ядра; модулям — двери)'),
)


def _on_protocol_boundary(unit):
    """Файл лежит в области, где чужой протокол назван каноном?"""
    return any(unit.rel.startswith(prefix) for prefix, _ in PROTOCOL_BOUNDARY_AREAS)


def _check_foreign_format(unit, module, rule):
    if _on_protocol_boundary(unit):
        return []
    if module == 'base64' and any(unit.rel == path for path, _ in BASE64_IDENTIFIER_FILES):
        return []
    out = []
    for node, name in _imports(unit.tree):
        if name.split('.')[0] == module:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, rule, unit.rel))
    return out


def _check_json_scope(unit):
    return _check_foreign_format(unit, 'json', RULE_JSON)


def _check_base64_scope(unit):
    return _check_foreign_format(unit, 'base64', RULE_BASE64)


def _check_dynamic_regex(unit):
    out = []
    for node in _calls(unit.tree):
        full = dotted(node.func)
        if not full or not full.startswith('re.'):
            continue
        if not node.args:
            continue
        pattern = node.args[0]
        if not (isinstance(pattern, ast.Constant) and isinstance(pattern.value, (str, bytes))):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_REGEX, full))
    return out


def _check_print_logging(unit):
    out = []
    for node, name in _imports(unit.tree):
        if name.split('.')[0] == 'logging':
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_PRINT, 'import logging'))
    for node in _calls(unit.tree):
        if isinstance(node.func, ast.Name) and node.func.id == 'print' and not unit.is_agent_example:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_PRINT, 'print()'))
    return out


def _check_license_header(unit):
    # Заголовок — ДВЕ СОСЕДНИЕ строки-комментария (SPDX, затем Copyright) в первых 25 строках: ровно так
    # их пишет и ищет `tools/add_license_headers.py`. Проверять «слово встретилось где-нибудь» нельзя —
    # тогда файл, который лишь УПОМИНАЕТ SPDX в тексте, считался бы подписанным.
    head = unit.lines[:25]
    for first, second in zip(head, head[1:]):
        if not (first.lstrip().startswith('#') and second.lstrip().startswith('#')):
            continue
        if 'SPDX-License-Identifier' in first and 'Copyright' in second:
            return []
    return [Violation(unit.rel, 1, 0, RULE_LICENSE, 'нет пары строк SPDX + Copyright в первых 25 строках')]


#: Прямой доступ к сегменту глобальных переменных мимо актов `global.var.*` (навык `globals-manager`, догма 1:
#: разделяемая память — внешняя среда). Межпроцессные примитивы «по имени» и хранилище живут в поставщике актов
#: (`kernel/acts/builtin/global/`) и в `sync/`; из остального ядра и из модулей — только акты. Тела актов модуля
#: (`modules/<модуль>/acts/**`) — сами акты: разделяемая память в них законна, как остальной внешний мир (решение
#: владельца 23.10: дверь хоста либы виртуальных дисков); глобальные переменные ядра они по-прежнему не трогают —
#: хранилище `kernel.acts.builtin.global` закрыто и им.
SRC_GLOBALS = 'globals-manager §1 догма 1 / architecture_040_kernel §5.2 (глобальные — только актами global.var.*)'
GLOBALS_SEGMENT_MODULES = ('sync.shared_memory',)
GLOBALS_STORE_PACKAGE = 'kernel.acts.builtin.global'


def _check_globals_segment(unit):
    out = []
    for node, name in _imports(unit.tree):
        if unit.module_act_body:
            break
        if any(name == module or name.startswith(module + '.') for module in GLOBALS_SEGMENT_MODULES):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_GLOBALS_SEGMENT, f'import {name}'))
    for node in _calls(unit.tree):
        full = dotted(node.func)
        if full not in ('importlib.import_module', 'import_module', '__import__') or not node.args:
            continue
        target = node.args[0]
        if (isinstance(target, ast.Constant) and isinstance(target.value, str)
                and (target.value == GLOBALS_STORE_PACKAGE or target.value.startswith(GLOBALS_STORE_PACKAGE + '.'))):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_GLOBALS_SEGMENT, target.value))
    return out


#: Мир слоя примитивов — только через поставщика `World` (`sync/world.py`; вердикт архитектора по вопросу 6
#: второго ревью): кто я, который час для heartbeat, жив ли процесс, его жетон старта примитив спрашивает у
#: вызываемых, данных при создании. Прямые вопросы к ОС о процессах и времени живут в двух файлах слоя — белый
#: список; физика ожидания (`time.monotonic` для дедлайна кванта, `time.sleep`) и субстрат примитива
#: (`multiprocessing`, сегмент, байтовый замок файла) — сам примитив, не мир.
SRC_WORLD = 'architecture_006_sync_primitives «Межпроцессный этаж» / вердикт по вопросу 6 второго ревью (мир — поставщиком)'
WORLD_PROVIDER_FILES = whitelist.whole_files()
SYNC_WORLD_CALLS = frozenset(('os.getpid', 'os.getppid', 'os.kill', 'time.time', 'time.time_ns', 'time.localtime',
                              'time.gmtime', 'os.times', 'os.uname'))
SYNC_WORLD_MODULES = frozenset(('ctypes', 'ctypes.util', 'signal', 'psutil'))


def _check_sync_world(unit):
    if unit.rel in WORLD_PROVIDER_FILES:
        return []
    out = []
    for node, name in _imports(unit.tree):
        if name in SYNC_WORLD_MODULES or name.split('.')[0] in SYNC_WORLD_MODULES:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SYNC_WORLD, f'import {name}'))
    for node in _calls(unit.tree):
        full = dotted(node.func)
        if full in SYNC_WORLD_CALLS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SYNC_WORLD, full))
        elif isinstance(node.func, ast.Name) and node.func.id == 'open':
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SYNC_WORLD, 'open()'))
    return out


RULE_THREADS = Rule(
    'bare_thread_primitives', SRC_006, NO_THREADS_AREAS,
    'голый примитив многопоточности: потоки и ожидания — только обёртками слоя 006, иначе поток стартует '
    'с пустым контекстом и белый список ядра видит «чистые» флаги',
    _check_bare_threads)
RULE_MODULE_BARE_TASK = Rule(
    'module_bare_task', SRC_060_TASKS, (AREA_MODULES,),
    'фоновые задачи модуль рождает только дверью контекста kernel_spawn_task_non_atomic: голая spawn_task слоя '
    'уносит в задачу флаги замка и обработчика постановщика и не даёт ей кадра и доклада о падении',
    _check_module_bare_task)
RULE_KERNEL_BARE_TASK = Rule(
    'kernel_bare_task', SRC_080_TASKS, (AREA_KERNEL,),
    'задачи ядра ставятся только дверью kernel/tasks.py: голая spawn_task слоя не даёт доклада о падении (080 §2 '
    'п.2), ожидаемые — с признаком «исход разбирает ожидающий», сторона без ядра — spawn_task_without_kernel',
    _check_kernel_bare_task)
RULE_NO_WAIT_FOR = Rule(
    'no_asyncio_wait_for', SRC_006_WAIT_FOR, NO_THREADS_AREAS,
    'asyncio.wait_for — ожидание мимо Правила 3: ни кванта, ни предиката актуальности, а по таймауту корутина '
    'отменяется посреди работы; срок — задачей ядра и TaskHandle.result_within_async (deadline_sanity слоя), без отмены',
    _check_no_asyncio_wait_for)
RULE_WORLD = Rule(
    'outside_world_outside_acts', SRC_041, NO_WORLD_AREAS,
    'всё взаимодействие с внешней средой — только актами внешнего взаимодействия: время, случайность, pid, '
    'окружение, файлы, сеть, процессы и потоки процесса — тоже внешняя среда (концепт 041 правило 1; арх 041_builtin '
    'домен sys; плашка п.6); импорт модуля внешнего мира, обращение к os вне чистых функций путей, open/input — отказ',
    _check_outside_world, world=True)
#: Где в `tests/` внешний мир трогается напрямую — поимённо, с причиной (ТЗ 1.15ж, пакет 6.20; вердикт 9.5). Тесты
#: ходят во внешний мир актами ядра или помощниками из `tests/_support/`; остальные места — оснастка, у которой ядра
#: нет или оно ещё не собрано, и манекены модулей (данные тестов, не тесты).
TESTS_WORLD_ALLOWED = (
    ('tests/_support/', 'помощники тестов: единственный дом прямого внешнего мира в тестах (оснастка — не образец)'),
    ('tests/stand/', 'стенды: живая система в дочерних процессах, оснастка процессов и файлов стенда'),
    ('tests/_dummies/', 'манекены модулей: данные тестов, а не тесты; грузятся как модули в процессах стенда'),
)


def _check_tests_world(unit):
    """Тот же запрет внешнего мира (`_check_outside_world` — один список запретов), применённый к тестам вне
    разрешённых папок `TESTS_WORLD_ALLOWED`; диагностика несёт собственное правило."""
    if unit.rel.startswith(tuple(prefix for prefix, _why in TESTS_WORLD_ALLOWED)):
        return []
    return [Violation(v.rel, v.line, v.col, RULE_TESTS_WORLD, v.detail) for v in _check_outside_world(unit)]


RULE_TESTS_WORLD = Rule(
    'tests_outside_world', SRC_TESTS_WORLD, (AREA_TESTS,),
    'прямой внешний мир в тесте: файлы, время, pid, окружение, процессы, случайность, сеть — только актами ядра либо '
    'помощниками из tests/_support/ (прямой внешний мир в tests/ живёт лишь в tests/_support/ и стендах tests/stand/; '
    'тесты не образец: копировать код из tests/ в ядро и модули запрещено)',
    _check_tests_world)
RULE_DYNAMIC_IMPORT = Rule(
    'dynamic_import', SRC_041, NO_WORLD_AREAS,
    'динамический импорт (importlib, __import__) — обход запретов по имени модуля; импорты системы статические',
    _check_dynamic_import)
RULE_ACT_BODY_IMPORT = Rule(
    'act_body_import_outside_acts', SRC_041, (AREA_KERNEL, AREA_MODULES),
    'импорт тел встроенных актов (kernel.acts.builtin) вне kernel/acts/: тело зовётся только конвейером менеджера '
    'актов, имя акта — из kernel/acts/names.py',
    _check_act_body_import)
RULE_KERNEL_LIB_FROM_MODULES = Rule(
    'kernel_lib_from_modules', 'architecture_040_kernel §6.3 (либы ядра модулям напрямую звать нельзя)',
    (AREA_MODULES, AREA_MODULE_LIBS),
    'модуль импортирует либу ядра (kernel.lib) напрямую: чистые утилиты ядра — для кода ядра; модулю — дверь '
    'kernel_*_atomic поверх либы, нет двери — просить её у ядра',
    _check_kernel_lib_from_modules)
RULE_META_RAW_IN_MODULES = Rule(
    'meta_raw_door_in_modules', 'architecture_011_meta §3 (правило владения без исключений)', (AREA_MODULES,),
    'доступ к сырым записям меты и восстановление полного ID чанка разрешены только ядру. '
    'Модуль использует публичные операции Meta и задаёт при создании только id_tail',
    _check_meta_raw_doors)
RULE_KERNEL_SCOPE_OUTSIDE_KERNEL = Rule(
    'kernel_scope_outside_kernel', 'architecture_041_acts §5 (ядро под чужим кадром — только перечнем мест ядра)',
    (AREA_MODULES, AREA_MODULE_LIBS),
    'модуль открывает участок «ядро от своего имени» (acting_as_kernel_scope): это подмена идентичности; места ядра '
    'перечислены в KERNEL_SCOPE_SITES, модулю такого участка нет',
    _check_kernel_scope_outside_kernel)
#: Модули стороны без ядра (ТЗ 1.15ж, пакет 6.11; вердикт 8.4): отвязанный чанк и источник его тела — вещь вакуума.
DETACHED_SIDE_FILES = ('kernel/serialization/structural/detached_chunk.py',)
#: Чего на стороне без ядра нет: актов, замка ядра и декораторов операций, дверей ядра.
DETACHED_FORBIDDEN_IMPORTS = ('kernel.acts', 'kernel.system_acts', 'kernel.atomic', 'kernel.lock', 'kernel.kernel')


def _check_detached_vacuum(unit):
    if unit.rel not in DETACHED_SIDE_FILES:
        return []
    out = []
    for node, names in import_nodes(unit.tree):
        # `from kernel import system_acts` — имя модуля в алиасе: сверяется и «модуль.алиас».
        if any(is_under(full, banned) for full in names for banned in DETACHED_FORBIDDEN_IMPORTS):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DETACHED_VACUUM, f'import {names[0]}'))
    for node in _calls(unit.tree):
        name = node.func.id if isinstance(node.func, ast.Name) else (
            node.func.attr if isinstance(node.func, ast.Attribute) else '')
        if name.startswith('kernel_') or name in ('atomic_operation', 'long_atomic_operation'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DETACHED_VACUUM, name))
    return out


RULE_DETACHED_VACUUM = Rule(
    'detached_chunk_vacuum', 'ТЗ 1.15ж пакет 6.11 (вердикт 8.4: отвязанный чанк — вещь вакуума)', (AREA_KERNEL,),
    'на стороне без ядра (отвязанный чанк) — акт, замок ядра или дверь kernel_*: там ядра нет, чанк читает своё тело '
    'сам',
    _check_detached_vacuum)
#: Места ядра, которые обязаны узнавать отвязанный чанк (решение архитектора к отчёту 1.15ж, вопрос 5): структурный
#: слой его рождает и разбирает, протоколы транспорта кладут его тело на провод, исполнение эффекторов отдаёт его
#: телу в пуле и превращает результат воркера в чанк ядра. Всем прочим он незачем: в мире с ядром чанк — чанк ядра.
DETACHED_ALLOWED_FILES = (
    'kernel/serialization/structural/detached_chunk.py', 'kernel/serialization/structural/context.py',
    'kernel/serialization/structural/kinds.py', 'kernel/transport/protocol.py', 'kernel/transport/text_protocol.py',
    'kernel/multimodal/execution.py', 'kernel/multimodal/manager.py',
)
DETACHED_CLASS = 'DetachedBinaryChunk'
DETACHED_MODULE = 'kernel.serialization.structural.detached_chunk'


def _check_detached_where_allowed(unit):
    if unit.rel in DETACHED_ALLOWED_FILES or unit.rel.startswith('tests/'):
        return []
    out = []
    for node, names in import_nodes(unit.tree):
        if any(full == DETACHED_MODULE or full.startswith(DETACHED_MODULE + '.') for full in names):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DETACHED_WHERE_ALLOWED,
                                 f'import {names[0]}'))
    return out


RULE_DETACHED_WHERE_ALLOWED = Rule(
    'detached_chunk_where_allowed', 'ТЗ 1.15ж пакет 6.11 (вердикт 8.4; решение к отчёту 1.15ж, вопрос 5)', (AREA_KERNEL,),
    'отвязанный чанк вне поимённого перечня мест ядра (DETACHED_ALLOWED_FILES): в мире с ядром чанк — чанк ядра; '
    'место, которому он правда нужен, вносится в перечень вердиктом',
    _check_detached_where_allowed)
RULE_THIRD_PARTY = Rule(
    'third_party_import', SRC_060, ALL_AREAS,
    'сторонний импорт: зависимостей у системы ровно ноль — либа своя (папка lib/ модуля с LIB.toml) или её нет; '
    'чужие — только из перечня, разрешённого владельцем (tools/own_libs.py)',
    _check_third_party)
RULE_SERIALIZER = Rule(
    'forbidden_serializer', SRC_078, SYSTEM_AREAS,
    'чужая сериализация: внутри системы одна — своя бинарная 078; байты в ней живут байтами',
    _check_forbidden_serializers)
RULE_JSON = Rule(
    'json_outside_protocol', SRC_078, FOREIGN_FORMAT_AREAS,
    'json вне границы чужого протокола: JSON живёт только там, где его требует чужая сторона (конфиги '
    'и конверты MCP, HTTP-API провайдеров, текст вызовов тулов от модели); внутри системы — 078',
    _check_json_scope)
RULE_BASE64 = Rule(
    'base64_outside_protocol', SRC_078, FOREIGN_FORMAT_AREAS,
    'base64 вне границы чужого протокола: внутри системы байты живут байтами, кодировать их в текст '
    'незачем; на чужой границе (data-URI, inline-данные MCP и HTTP) он неизбежен — и только там',
    _check_base64_scope)
RULE_REGEX = Rule(
    'dynamic_regex', 'discipline_plate п.5 (re — только статичные шаблоны из кода; остальное — TyphonRegex)',
    SYSTEM_AREAS,
    'регекс по нелитеральному шаблону: шаблон от агента или извне идёт в TyphonRegex, не в re',
    _check_dynamic_regex)
RULE_PRINT = Rule(
    'print_or_logging', SRC_PLATE_8, SYSTEM_AREAS,
    'print или logging в коде системы: логгера в системе нет, есть оповещения ядра с кодом',
    _check_print_logging)
RULE_LICENSE = Rule(
    'license_header', SRC_LICENSE, ALL_AREAS,
    'файл кода без заголовка лицензии; дописать: python tools/add_license_headers.py (линтер не чинит)',
    _check_license_header)

RULE_SYNC_WORLD = Rule(
    'sync_world_outside_provider', SRC_WORLD, (AREA_SYNC,),
    'сведения о мире (pid, живость процесса, жетон старта, часы heartbeat) примитив слоя спрашивает у поставщика '
    'World, данного при создании; прямые вопросы к ОС — только в sync/os_world.py и sync/processes.py',
    _check_sync_world)
RULE_GLOBALS_SEGMENT = Rule(
    'globals_segment_outside_acts', SRC_GLOBALS, (AREA_KERNEL, AREA_MODULES),
    'сегмент глобальных переменных мимо актов: разделяемая память — внешняя среда; читать, писать, создавать и '
    'удалять переменные — только актами global.var.* (обёртки kernel_global_* зовут их же)',
    _check_globals_segment)

#: Маленький читатель точки входа — единственный файл `launch/`, где файл открывается мимо актов: он и ведёт запись
#: сборки (070 §2 п.3; вердикт архитектора по вопросу 6 отчёта 1.14).
LAUNCH_READER_FILE = 'launch/small_file_reader.py'


def _check_launch_reads(unit):
    if unit.rel == LAUNCH_READER_FILE:
        return []
    return [Violation(unit.rel, node.lineno, node.col_offset, RULE_LAUNCH_READS, 'open()')
            for node in _calls(unit.tree) if isinstance(node.func, ast.Name) and node.func.id == 'open']


RULE_LAUNCH_READS = Rule(
    'launch_reads_through_reader', SRC_LAUNCH_READS, (AREA_LAUNCH,),
    'точка входа открывает файл мимо маленького читателя: такого чтения нет в записи сборки; читать только '
    'launch/small_file_reader.py (SmallFileReader)',
    _check_launch_reads)

RULES = [
    RULE_LAUNCH_READS, RULE_THREADS, RULE_MODULE_BARE_TASK, RULE_KERNEL_BARE_TASK, RULE_NO_WAIT_FOR, RULE_WORLD, RULE_TESTS_WORLD, RULE_DYNAMIC_IMPORT, RULE_ACT_BODY_IMPORT, RULE_KERNEL_LIB_FROM_MODULES,
    RULE_META_RAW_IN_MODULES, RULE_KERNEL_SCOPE_OUTSIDE_KERNEL, RULE_DETACHED_VACUUM, RULE_DETACHED_WHERE_ALLOWED, RULE_THIRD_PARTY,
    RULE_SERIALIZER,
    RULE_JSON, RULE_BASE64, RULE_REGEX, RULE_PRINT, RULE_LICENSE, RULE_GLOBALS_SEGMENT, RULE_SYNC_WORLD,
]
