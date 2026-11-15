# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер «готовый механизм берётся, а не пишется заново» (ревизия заходов 1.1–1.10, этап 11; плашка п.18).

Пять правил по файлу против повторения находок ревью `docs_ru/dev/TZ/code_reviews/phase1_01_10_review.md`:
приватные поля коллекций слоя снаружи слоя (F-02); константный `sanity` (F-05); вывод идентичности мимо
`kernel/action_context.py` (F-07); приватное чужой подсистемы ядра через её поле (F-16, F-21); литерал
перечисления ядра вне файла-владельца (S-08…S-12).

Правило по репозиторию целиком (`REPO_RULES`): текст-маркер заглушки секретного аргумента написан ровно в одном
файле (`kernel/tools/texts.py`) — вторая строка того же смысла это второй образец, который модель возвращает как
значение (трасса `larch_20261114_131021`; ТЗ `TZ_secret_placeholder_single_source`, В5). Маркер линтер читает из
литерала константы владельца: своего написания у линтера нет, иначе проверка разойдётся с кодом ровно там, где
должна была его ловить; сбой чтения — отказ с адресом, не молчание.

Детекторы — упрощённые, по синтаксическому дереву, как велит ТЗ ревизии; что они не ловят — ловят contract-тесты
(`test_feed_api`, `test_activities_public_contract`). Исключения — только областью или файлом, названным
вердиктом: до вердикта архитектора по F-02 и F-21 два файла стоят в таблице `PENDING_VERDICTS` с адресом вопроса
в ревью; как только вердикт исполнен, строка снимается, и правило действует без скидок.
"""
import ast
import os

from tools.lint.core import (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULE_LIBS, AREA_MODULES, AREA_SYNC, SKIP_DIRS,
                             SYSTEM_AREAS, Rule, Violation, area_of, dotted)

SRC_006_5 = 'architecture_006_sync_primitives §5 (составные операции — методами коллекции, никогда замком снаружи)'
SRC_006_2 = 'architecture_006_sync_primitives §2 (вердикт v26.53-gd: always_wait не существует; sanity — минимум)'
SRC_040_2_1 = 'architecture_040_kernel §2.1 (идентичность — из ActionContext, одно место) + architecture_060 «Имя модуля»'
SRC_040_1_1 = 'architecture_040_kernel §1.1, §3.0 (подсистемы — через публичные операции); навык kernel §9'

#: Файлы, где правило временно молчит: вопрос архитектору поставлен ревью, код помечен `CANON-QUESTION`;
#: строка снимается вместе с исполнением вердикта (отчёт ревизии, раздел «Вопросы архитектору»).
PENDING_VERDICTS = {
    'sync_private_access': {},
    'constant_sanity': {},
    'foreign_private_access': {},
}

#: Приватные поля коллекций и замков слоя `sync/` — контракт слоя с самим собой.
LAYER_PRIVATE = frozenset(('_items', '_lock', '_held', '_read', '_write', '_condition'))
#: Методы слоя, чей первый позиционный аргумент — `sanity` (навык sync-primitives §3).
SANITY_METHODS = frozenset(('acquire', 'acquire_read', 'acquire_write', 'held', 'read_held', 'write_held', 'wait',
                            'dequeue', 'join', 'result', 'result_async', 'reading', 'writing'))
#: Файлы, которым принадлежит вывод идентичности и источника оповещения.
IDENTITY_OWNERS = ('kernel/action_context.py', 'kernel/notifications.py')


def _pending(rule_id, unit):
    return unit.rel in PENDING_VERDICTS.get(rule_id, ())


def _is_self(node):
    return isinstance(node, ast.Name) and node.id in ('self', 'cls')


def _check_sync_private_access(unit):
    if _pending('sync_private_access', unit):
        return []
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Attribute) and node.attr in LAYER_PRIVATE and not _is_self(node.value):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SYNC_PRIVATE, ast.unparse(node)))
    return out


def _trivially_true(func):
    body = [stmt for stmt in func.body
            if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))]
    return (len(body) == 1 and isinstance(body[0], ast.Return) and isinstance(body[0].value, ast.Constant)
            and body[0].value.value is True)


def _constant_predicate(node, trivial_names):
    if isinstance(node, ast.Lambda):
        return isinstance(node.body, ast.Constant) and node.body.value is True
    return isinstance(node, ast.Name) and node.id in trivial_names


def _check_constant_sanity(unit):
    if _pending('constant_sanity', unit):
        return []
    trivial = {func.name for func in ast.walk(unit.tree)
               if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and _trivially_true(func)}
    out = []
    # Фабрика sanity (функция с «sanity» в имени) с веткой, возвращающей постоянный предикат, — тот же always_wait,
    # спрятанный за именем (ТЗ 1.15ж, пакет 4.2: X-03, BL-02).
    for func in ast.walk(unit.tree):
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and 'sanity' in func.name:
            for node in ast.walk(func):
                if isinstance(node, ast.Return) and node.value is not None and _constant_predicate(node.value, trivial):
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONSTANT_SANITY,
                                         f'{func.name} → {ast.unparse(node.value)}'))
    for node in ast.walk(unit.tree):
        if not isinstance(node, ast.Call):
            continue
        candidates = [keyword.value for keyword in node.keywords if keyword.arg == 'sanity']
        if isinstance(node.func, ast.Attribute) and node.func.attr in SANITY_METHODS and node.args:
            candidates.append(node.args[0])
        for candidate in candidates:
            if _constant_predicate(candidate, trivial):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONSTANT_SANITY,
                                     ast.unparse(candidate)))
                break
    return out


def _check_identity_outside_action_context(unit):
    if unit.rel in IDENTITY_OWNERS:
        return []
    out = []
    for node in ast.walk(unit.tree):
        if not (isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)):
            continue
        first = node.values[0]
        derived = isinstance(first, ast.Call) and (dotted(first.func) or '').endswith('current_module')
        literal = any(isinstance(value, ast.Constant) and value.value == 'kernel' for value in node.values[1:])
        if derived or literal:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_IDENTITY, ast.unparse(node)))
    return out


def _subsystem_fields(tree):
    """Поля `self._x`, в которые файл кладёт подсистему ядра: `self._x = self._kernel.<имя>` / `= kernel.<имя>`."""
    fields = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
            if (isinstance(target, ast.Attribute) and _is_self(target.value) and target.attr.startswith('_')
                    and isinstance(value, ast.Attribute) and not value.attr.startswith('_')
                    and (dotted(value.value) in ('self._kernel', 'kernel'))):
                fields.add(target.attr)
    return fields


#: Выражения, обозначающие само ядро: от них к подсистеме — `<ядро>.<подсистема>._x` чужое приватное.
KERNEL_CHAINS = frozenset({'self._kernel', 'kernel', 'self._manager.kernel', 'manager.kernel', 'self.manager.kernel'})


def _private_attr(name):
    return name.startswith('_') and not name.startswith('__')


def _check_foreign_private_access(unit):
    if _pending('foreign_private_access', unit):
        return []
    fields = _subsystem_fields(unit.tree)
    out = []
    for func in ast.walk(unit.tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        aliases = set()
        for node in ast.walk(func):
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Attribute) and _is_self(node.value.value)
                    and node.value.attr in fields):
                aliases.add(node.targets[0].id)
        for node in ast.walk(func):
            if not (isinstance(node, ast.Attribute) and _private_attr(node.attr)):
                continue
            owner = node.value
            # Чужое — подсистема в поле, её псевдоним и само ядро: параметр `kernel` или поле `self._kernel`
            # (второе ревью, R-16: дверь задач ходила в приватное `Kernel`, детектор этого не видел).
            # И цепочка от ядра к подсистеме: `self._kernel.<подсистема>._x`, `kernel.<подсистема>._x`,
            # `self._manager.kernel.<подсистема>._x` (ТЗ 1.15ж, пакет 4.7: X-08 — детектор этого не видел).
            foreign = ((isinstance(owner, ast.Attribute) and _is_self(owner.value)
                        and (owner.attr in fields or owner.attr == '_kernel'))
                       or (isinstance(owner, ast.Name) and (owner.id in aliases or owner.id == 'kernel'))
                       or (isinstance(owner, ast.Attribute) and not owner.attr.startswith('_')
                           and dotted(owner.value) in KERNEL_CHAINS))
            if foreign:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_FOREIGN_PRIVATE, ast.unparse(node)))
    return out


RULE_SYNC_PRIVATE = Rule(
    'sync_private_access', SRC_006_5, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'приватное поле коллекции или замка слоя снаружи слоя: нет нужного метода — расширение слоя с contract-тестом, '
    'не обход',
    _check_sync_private_access)
RULE_CONSTANT_SANITY = Rule(
    'constant_sanity', SRC_006_2, (AREA_SYNC, AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES, AREA_MODULE_LIBS),
    'константный sanity (lambda: True или функция «return True»): это always_wait под другим именем; минимум — '
    'holders_alive_sanity(замок) или предикат владельца',
    _check_constant_sanity)
RULE_IDENTITY = Rule(
    'identity_outside_action_context', SRC_040_2_1, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'вывод идентичности вызывающего мимо kernel/action_context.py (current_module() or …, литерал «kernel»): '
    'владение — только current_identity() и KERNEL_IDENTITY',
    _check_identity_outside_action_context)
RULE_FOREIGN_PRIVATE = Rule(
    'foreign_private_access', SRC_040_1_1, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES),
    'приватное другой подсистемы или самого Kernel (через поле подсистемы, параметр kernel, self._kernel): '
    'подсистемы говорят публичными функциями с классом атомарности в имени; нет нужной — она добавляется владельцу',
    _check_foreign_private_access)

#: Перечисления ядра: литерал → файлы-владельцы констант (второе ревью, S-08…S-12). Снаружи владельца литерал
#: такого перечисления — дефект: опечатка ловится только в рантайме, а второе написание расползается.
_NOTIFICATIONS = ('kernel/notifications.py',)
_CONTEXT = ('kernel/action_context.py',)
_ATOMIC = ('kernel/atomic.py',)
_SETTINGS = ('kernel/settings.py',)
ENUMERATION_OWNERS = {
    'TRACE': _NOTIFICATIONS, 'DEBUG': _NOTIFICATIONS, 'INFO': _NOTIFICATIONS, 'WARNING': _NOTIFICATIONS,
    'ERROR': _NOTIFICATIONS, 'CRITICAL': _NOTIFICATIONS,
    'module_function': _CONTEXT, 'tool_body': _CONTEXT, 'handler': _CONTEXT, 'public_function': _CONTEXT,
    'effector': _CONTEXT, 'atomic_operation': _CONTEXT, 'task': _CONTEXT, 'snapshot_load': _CONTEXT,
    'act': _CONTEXT + _ATOMIC,                      # вид кадра и вид гейта — два перечисления с общим словом
    'atomic_act': _ATOMIC, 'iterative_search': _ATOMIC, 'long_atomic': _ATOMIC, 'task_wait': _ATOMIC,
    'kernel_': ('kernel/lib/names.py',),
    # Реакции настроек менеджера блоков (ТЗ 1.15ж, пакет 4.9: S-11): владелец — таблица настроек.
    # «Отказ» — слово трёх перечислений: реакция настройки, исход решения о температуре блока, политики снимков.
    'warn': _SETTINGS, 'raise': _SETTINGS, 'keep_hot': _SETTINGS,
    'refuse': _SETTINGS + ('kernel/blocks/manager.py', 'kernel/snapshots/model.py'),
}
SRC_ENUMERATIONS = 'навык general-coding §8 (имена — по файлам); концепт 040 (уровни оповещений); арх 040 §2.1 (виды кадров)'


def _check_enumeration_literals(unit):
    out = []
    exported = set()                                   # строки `__all__` — имена, не перечисления
    for node in ast.walk(unit.tree):
        if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '__all__' for t in node.targets)):
            exported.update(id(item) for item in ast.walk(node.value) if isinstance(item, ast.Constant))
    for node in ast.walk(unit.tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in exported:
            continue
        owners = ENUMERATION_OWNERS.get(node.value)
        if owners is not None and unit.rel not in owners:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_ENUMERATION_LITERAL,
                                 f'{node.value!r} — константа из {" или ".join(owners)}'))
    return out


RULE_ENUMERATION_LITERAL = Rule(
    'enumeration_literal_outside_owner', SRC_ENUMERATIONS, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES),
    'литерал перечисления ядра (уровень оповещения, вид кадра контекста, вид гейта замка, ядерный префикс) вне '
    'файла-владельца: берётся константа владельца — одно написание, опечатка ловится до запуска',
    _check_enumeration_literals)

#: Файл-владелец текста заглушки секретного аргумента: единственное место в системе, где она написана.
STUB_OWNER = 'kernel/tools/texts.py'
#: Имя константы, из которой линтер берёт маркер: своего написания маркера у линтера нет (В5), иначе проверка
#: разошлась бы с кодом в тот же миг, что и тексты в ленте.
STUB_MARKER = 'SECRET_PLACEHOLDER_MARKER'
#: Что сканируется: код и данные поведения модулей (`banks/*.toml`, `settings.toml`) — исторически второй образец
#: заглушки жил именно в настройках распознавателя, а не в коде.
STUB_SUFFIXES = ('.py', '.toml')
SRC_SECRET_STUB = ('концепт «Секретные аргументы тулов»; арх модуля recognizer §13; '
                   'ТЗ TZ_secret_placeholder_single_source §2 и §8 (решение владельца 15.11, В5)')


class StubSourceError(ValueError):
    """Владелец текста заглушки не читается: правило отказывает с адресом, а не молчит."""


def read_stub_marker(root):
    """Маркер заглушки — из литерала константы владельца (`ast`, без импорта ядра: линтер не поднимает мир)."""
    path = os.path.join(root, *STUB_OWNER.split('/'))
    if not os.path.isfile(path):
        raise StubSourceError(f'{STUB_OWNER}: файл-владелец текста заглушки не найден')
    with open(path, encoding='utf-8') as stream:
        tree = ast.parse(stream.read(), filename=STUB_OWNER)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        else:
            continue
        if STUB_MARKER not in names:
            continue
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and node.value.value):
            raise StubSourceError(f'{STUB_OWNER}:{node.lineno}: {STUB_MARKER} — непустая строка-литерал')
        return node.value.value
    raise StubSourceError(f'{STUB_OWNER}: константы {STUB_MARKER} нет — линтер не знает, что искать')


def stub_files(root):
    """Файлы системных областей с текстами: `[(путь от корня, путь на диске)]` (тесты — фикстуры, их не судят)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        inside_module = os.path.relpath(dirpath, root).replace(os.sep, '/').split('/')[0] == AREA_MODULES
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and (not d.startswith('.') or inside_module)]
        for name in sorted(filenames):
            if not name.endswith(STUB_SUFFIXES):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            if area_of(rel) in SYSTEM_AREAS:
                out.append((rel, path))
    return out


def check_stub_single_source(root, units):
    """Строка-маркер заглушки вне файла-владельца → нарушение на каждой строке, где она написана.

    `units` не нужны: банки текстов и `settings.toml` — не питон, разобранных файлов среди них нет, а именно там
    второй образец и заводят. Регистр не спасает: сравнение приведено к нижнему."""
    try:
        marker = read_stub_marker(root).casefold()
    except (StubSourceError, OSError, SyntaxError, UnicodeDecodeError) as error:
        return [Violation(STUB_OWNER, 1, 0, RULE_STUB_SINGLE_SOURCE, str(error))]
    out = []
    for rel, path in stub_files(root):
        if rel == STUB_OWNER:
            continue
        with open(path, encoding='utf-8', errors='replace') as stream:
            for number, line in enumerate(stream, 1):
                if marker in line.casefold():
                    out.append(Violation(rel, number, 0, RULE_STUB_SINGLE_SOURCE,
                                         f'текст заглушки написан здесь: берут SECRET_PLACEHOLDER и {STUB_MARKER} '
                                         f'из {STUB_OWNER}'))
    return out


RULE_STUB_SINGLE_SOURCE = Rule(
    'secret_stub_single_source', SRC_SECRET_STUB, SYSTEM_AREAS,
    'текст-маркер заглушки секретного аргумента пишется ровно в одном месте: второй образец модель возвращает '
    'как значение и ходит гадать вместо работы',
    lambda unit: [])

RULES = [RULE_SYNC_PRIVATE, RULE_CONSTANT_SANITY, RULE_IDENTITY, RULE_FOREIGN_PRIVATE, RULE_ENUMERATION_LITERAL]
#: Правила по репозиторию целиком: `run.py` зовёт их один раз на все разобранные файлы.
REPO_RULES = [(RULE_STUB_SINGLE_SOURCE, check_stub_single_source)]
