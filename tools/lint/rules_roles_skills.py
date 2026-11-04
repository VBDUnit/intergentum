# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер ролей и навыков (решение владельца 04.11): правила о файлах прав модулей — ролях (`.roles/*.md`) и навыках
(`.skills/**/*.md`) — по файлам репозитория, без запуска системы. Отдельный набор правил в общем каркасе линтера.

Опасные утверждения в правах на тулы (решение владельца 02.11): ограничение аргумента, которое не ограничивает
ничего (`const.true`), выкидывает всю механику прав — проверку аргументов деревьями утверждений. Перечень опасных
утверждений с предупреждениями — `tools/lint/data/dangerous_assertions.txt` (строка: имя, табуляция, предупреждение).
На этапе разработки системы употребление — отказ; потом правило станет предупреждением.

- `dangerous_assertion_in_rights` (по репозиторию): файлы прав модулей — роли (`.roles/*.md`) и навыки
  (`.skills/**/*.md`). Права окна интерфейса (`.gui/rights/*.yaml`) правило не судит: человеку в окне можно всё
  (решение владельца 03.11).

Права, которые модуль выдаёт кодом (самовыдача тулом), правило не судит (поправка владельца 02.11: запрет — для ролей
и навыков; тул и так волен делать кодом что угодно). В markdown судятся шапка роли и блоки кода (права и
  их примеры), проза — нет: она вправе назвать опасное утверждение, объясняя запрет.

- `interroom_twin_in_rights` (по репозиторию, подсказка): в одном файле прав есть права и на `X`, и на `X_interroom`
  (решение владельца 04.11, навык `roles` §4: межкомнатный близнец покрывает обычный — право на `X` лишнее, а
  лишний тул топит модель). Подсказка, а не отказ: владелец просил предупреждать; строка — у права на обычный тул.

- `role_convention` (по репозиторию): конвенция ролей «вопросы вверх по лестнице» (решения архитектора 23.10 и 27.10;
  решение владельца 04.11 — проверка переехала сюда из сборки роли модулем ролей). У роли есть право узнать родителя —
  кроме верхних ролей из данных; роль, создающая агентов, может им писать; у роли есть `finish_task`. Данные —
  `tools/lint/data/role_convention.toml`. Каждый файл роли судится сам по себе: права доп-ролей выбирает создатель
  агента во время работы, линтер их не видит. Отказ: у правила есть точная форма без ложных срабатываний.

Имя опознаётся целым словом: `const.true` — да, `const.trueish` и `xconst.true` — нет. Политики модулей (деревья отбора,
а не права) правило не смотрит."""
import os
import re
import tomllib

from kernel.includes import IncludeEntry, IncludeError, IncludeOptions
from kernel.includes import expand as include_engine
from kernel.lib import yaml as kernel_yaml
from kernel.lib.paths import sanitize_path
from modules.roles import packs
from tools.lint.core import LEVEL_HINT, MODULE_AREAS, Rule, Violation

SRC = ('решение владельца 02.11 (разбор трассы fir): ограничение аргумента права обязано ограничивать; перечень — '
       'tools/lint/data/dangerous_assertions.txt; навык tool-rights')
LIST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'dangerous_assertions.txt')
#: Файлы прав модулей: путь от папки модуля → подходит ли.
RIGHTS_DIRS = ('.roles', '.skills')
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


def rights_files(root):
    """Файлы прав модулей: `modules/<модуль>/{.roles,.skills}/**` с суффиксами прав."""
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
    pattern = _pattern(names) if names else None
    out = []
    for path in rights_files(root):
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        for number, line in expanded_rights(path)[0] if pattern is not None else ():
            out.extend(Violation(rel, number, match.start(), RULE_RIGHTS, f'{match.group(1)}: {names[match.group(1)]}')
                       for match in pattern.finditer(line))
    return sorted(set(out), key=lambda item: (item.line, item.col, item.detail))


def rights_text(path, text):
    """Где в файле живут права. YAML — весь файл. Markdown (роль, навык) — шапка роли между `---` и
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


SRC_TWINS = 'решение владельца 04.11: право на X_interroom покрывает X — права на X в той же роли нет; навык roles §4'
INTERROOM_SUFFIX = '_interroom'
#: Право в шапке роли или в блоке `tool-grants`: элемент списка `- tool: <имя>`.
_GRANT = re.compile(r'^\s*-\s*tool:\s*([A-Za-z0-9_]+)\s*$')


def check_twins(root, units):
    out = []
    for path in rights_files(root):
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        granted = {}
        for number, line in expanded_rights(path)[0]:
            match = _GRANT.match(line)
            if match:
                granted.setdefault(match.group(1), number)
        for name, number in sorted(granted.items(), key=lambda item: item[1]):
            twin = name + INTERROOM_SUFFIX
            if twin in granted:
                out.append(Violation(rel, number, 0, RULE_TWINS, f'{twin} покрывает {name}'))
    return out


RULE_RIGHTS = Rule('dangerous_assertion_in_rights', SRC, MODULE_AREAS,
                   'опасное утверждение в файле прав модуля (роль, навык, права GUI-активности)', lambda unit: [])

RULE_TWINS = Rule('interroom_twin_in_rights', SRC_TWINS, MODULE_AREAS,
                  'право и на тул, и на его межкомнатного близнеца: близнец покрывает обычный — право на обычный лишнее',
                  lambda unit: [], level=LEVEL_HINT)

SRC_CONVENTION = ('конвенция ролей «вопросы вверх по лестнице» (решения архитектора 23.10 и 27.10; решение владельца '
                  '04.11: верхние роли — списком снаружи роли, проверка — линтером); данные — '
                  'tools/lint/data/role_convention.toml; навык roles §4–§5')
CONVENTION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'role_convention.toml')
CONVENTION_KEYS = ('top_roles', 'parent_tools', 'child_tools', 'spawn_tools', 'finish_tools')
#: Ключ верхнего уровня шапки роли (`name:`, `tools:`, `deny:` …) и элемент списка запретов `- <тул>`.
_KEY = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*):(.*)$')
_DENIED = re.compile(r'^\s*-\s*([A-Za-z0-9_]+)\s*$')


def read_convention(path=CONVENTION_FILE):
    """Данные конвенции → `{ключ: кортеж имён}`; нет ключа или не список строк — `ValueError` с путём."""
    with open(path, 'rb') as stream:
        raw = tomllib.load(stream)
    out = {}
    for key in CONVENTION_KEYS:
        value = raw.get(key)
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f'{path}: {key} — список непустых строк, получено {value!r}')
        out[key] = tuple(value)
    return out


def role_header(text, path=None):
    """Шапка файла роли → `(имя, строка имени, права, запреты)` или `None`, если шапки нет. Права — элементы
    `- tool: <имя>` секции `tools:`, запреты — `- <имя>` (или `- tool: <имя>`) секции `deny:`; с `path` — пачки прав
    шапки развёрнуты (строки пачки — под номером строки директивы)."""
    header = _header_lines(text)
    if header is None:
        return None
    if path is not None:
        header = _expand_numbered(path, header, [])
    name, name_line, section = None, 1, None
    granted, denied = set(), set()
    for number, line in header:
        key = _KEY.match(line)
        if key:
            section = key.group(1)
            if section == 'name':
                name, name_line = key.group(2).strip().strip('"\''), number
            continue
        grant = _GRANT.match(line)
        if section == 'tools' and grant:
            granted.add(grant.group(1))
        elif section == 'deny':
            plain = grant or _DENIED.match(line)
            if plain:
                denied.add(plain.group(1))
    return name, name_line, granted, denied


def role_files(root):
    """Файлы ролей модулей: `modules/<модуль>/.roles/*.md` (подпапки — не роли)."""
    base = os.path.join(root, 'modules')
    if not os.path.isdir(base):
        return []
    out = []
    for module in sorted(os.listdir(base)):
        top = os.path.join(base, module, '.roles')
        if os.path.isdir(top):
            out.extend(os.path.join(top, name) for name in sorted(os.listdir(top))
                       if name.endswith('.md') and os.path.isfile(os.path.join(top, name)))
    return out


def check_convention(root, units):
    rule = read_convention()
    out = []
    for path in role_files(root):
        with open(path, encoding='utf-8') as stream:
            header = role_header(stream.read(), path)
        if header is None:
            continue
        name, line, granted, denied = header
        granted -= denied
        gaps = []
        if name not in rule['top_roles'] and not granted & set(rule['parent_tools']):
            gaps.append(f'нет права узнать родителя ({", ".join(rule["parent_tools"])})')
        spawns = sorted(granted & set(rule['spawn_tools']))
        if spawns and not granted & set(rule['child_tools']):
            gaps.append(f'создаёт агентов ({", ".join(spawns)}), но не может им писать ({", ".join(rule["child_tools"])})')
        if not granted & set(rule['finish_tools']):
            gaps.append(f'нет права завершить задачу ({", ".join(rule["finish_tools"])})')
        if gaps:
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            out.append(Violation(rel, line, 0, RULE_CONVENTION, f'роль {name}: {"; ".join(gaps)}'))
    return out


RULE_CONVENTION = Rule('role_convention', SRC_CONVENTION, MODULE_AREAS,
                       'роль вне конвенции ролей: вопросы идут вверх по лестнице, создавший агентов пишет им, '
                       'задача завершается finish_task', lambda unit: [])

# --- пачки прав (ТЗ `TZ_rights_packs` §6; решения владельца 04.11, В5 — отказ) ---

SRC_PACKS = ('ТЗ «Пачки прав» §2–§3, §6 (решения владельца 04.11): пачка прав — `.roles/parts/*.yaml`, подключается '
             'строкой `@путь` с первой колонки в секции tools: / deny:, из папки своего модуля или критического')
TABLE_FILE = 'modules_table.toml'
GRANTS_LABEL = 'tool-grants'
_FENCES = ('```', '~~~')
_OPTIONS = IncludeOptions()


def _read_entry(request):
    """Ответ на запрос файла генератора включений ядра — чтение линтером самим."""
    try:
        with open(request.path, 'rb') as stream:
            data = stream.read()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return IncludeEntry(request.path, None, None, None, None)
    return IncludeEntry(request.path, data.decode('utf-8', errors='replace'), 'utf-8', len(data), None)


def _drive(text, folder):
    """Разворот текста генератором включений ядра (`kernel.includes.expand`) с чтением файлов линтером →
    `(текст, прочитанные пути)`; сбой разворота — `IncludeError` ядра."""
    walk = include_engine.expand(include_engine.new_state(_OPTIONS, lambda: None), text, folder)
    read = []
    try:
        request = next(walk)
        while True:
            read.append(request.path)
            request = walk.send(_read_entry(request))
    except StopIteration as stop:
        return stop.value, read


def _has_kernel_directive(line, folder):
    """Нашло бы ядро в строке директиву включения (любую: `@путь` в тексте, «#Read before …»)."""
    walk = include_engine.expand(include_engine.new_state(_OPTIONS, lambda: None), line, folder)
    try:
        next(walk)
    except StopIteration:
        return False
    return True


def _pack_path(folder, directive):
    return sanitize_path(os.path.join(folder, directive))


def _header_lines(text):
    """Шапка файла роли между `---` → `[(номер строки, строка)]` или `None`."""
    lines = text.split('\n')
    if not lines or lines[0].strip() != '---':
        return None
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
    if end is None:
        return None
    return [(number + 1, lines[number]) for number in range(1, end)]


def _grants_blocks(text):
    """Блоки `tool-grants` навыка → списки `[(номер строки, строка)]` содержимого."""
    out, current, fence = [], None, None
    for number, line in enumerate(text.split('\n'), 1):
        stripped = line.strip()
        if fence is None:
            opener = next((mark for mark in _FENCES if stripped.startswith(mark)), None)
            if opener is not None:
                fence = opener
                current = [] if stripped[len(opener):].strip() == GRANTS_LABEL else None
            continue
        if stripped.startswith(fence) and not stripped.lstrip(fence[0]):
            if current is not None:
                out.append(current)
            fence = current = None
        elif current is not None:
            current.append((number, line))
    return out


def _rights_parts(path, text):
    """Части файла прав, где стоят директивы пачек: шапка роли и блоки `tool-grants` навыка (`.md`) либо пачка
    целиком (`.yaml`) — списки `[(номер строки, строка)]`."""
    if not path.endswith('.md'):
        return [list(enumerate(text.split('\n'), 1))]
    parts = []
    header = _header_lines(text)
    if header is not None and os.sep + '.roles' + os.sep in path:
        parts.append(header)
    parts.extend(_grants_blocks(text))
    return parts


def _expand_numbered(path, numbered, problems):
    """Строки части с развёрнутыми пачками: строки пачки — под номером строки директивы. Пачка, которую не прочесть
    (нет файла, цикл, предел ядра), — в `problems` как `(номер, причина)`, её строк нет."""
    folder = os.path.dirname(path)
    out = []
    for number, line in numbered:
        if not packs.is_directive(line):
            out.append((number, line))
            continue
        try:
            expanded, _read = _drive(line.rstrip(), folder)
        except IncludeError as error:
            problems.append((number, str(error)))
            continue
        out.extend((number, item) for item in expanded.split('\n'))
    return out


def expanded_rights(path):
    """Строки прав файла с развёрнутыми пачками `[(номер, строка)]` (номер — в самом файле) и сбои пачек. Markdown —
    шапка роли и блоки кода (права и их примеры), строки вне прав не входят; YAML — весь файл."""
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    kept = rights_text(path, text).split('\n')
    numbered = [(index, line) for index, line in enumerate(kept, 1) if line or not path.endswith('.md')]
    problems = []
    return _expand_numbered(path, numbered, problems), problems


def _critical(root):
    path = os.path.join(root, TABLE_FILE)
    if not os.path.isfile(path):
        return set()
    with open(path, 'rb') as stream:
        table = tomllib.load(stream)
    return {name for name, row in table.items() if isinstance(row, dict) and row.get('critical') is True}


def _module_of(root, path):
    rel = os.path.relpath(path, os.path.join(root, 'modules')).split(os.sep)
    return rel[0] if len(rel) > 1 and rel[0] != '..' else None


def _directives(root):
    """Все директивы пачек в файлах прав: `(файл, номер строки, путь директивы, секция)`; секция — ключ части, под
    которым стоит директива (у пачки — `None`: её секция — от подключившего)."""
    for path in rights_files(root):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        for part in _rights_parts(path, text):
            section = None
            for number, line in part:
                if packs.is_directive(line):
                    yield path, number, line.rstrip()[1:], section
                elif line and not line[0].isspace() and not line.startswith('#') and ':' in line:
                    section = line.split(':', 1)[0].strip()


def _rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, '/')


def check_pack_directives(root, units):
    out = []
    for path in rights_files(root):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        folder = os.path.dirname(path)
        for part in _rights_parts(path, text):
            for number, line in part:
                if not packs.is_directive(line) and _has_kernel_directive(line, folder):
                    out.append(Violation(_rel(root, path), number, 0, RULE_PACK_DIRECTIVE,
                                         'включение в правах — только отдельной строкой «@путь» с первой колонки; '
                                         '«@» в тексте — в обратных кавычках'))
    return out


def check_pack_sources(root, units):
    critical = _critical(root)
    out = []
    for path, number, directive, _section in _directives(root):
        pack = _pack_path(os.path.dirname(path), directive)
        own, source = _module_of(root, path), _module_of(root, pack)
        if source is None or (source != own and source not in critical):
            out.append(Violation(_rel(root, path), number, 0, RULE_PACK_SOURCE,
                                 f'пачка {directive} — из модуля {source or "вне modules/"}: пачка берётся только из '
                                 f'своего модуля ({own}) или критического (табель {TABLE_FILE})'))
    return out


def _check_alone(root, pack, section, out):
    """Пачка сама по себе: `<секция>:` + текст (строки-директивы — пустыми) — строгий YAML; права — с `tool`,
    запреты — строки. Нарушение — в файле пачки, на её строке."""
    with open(pack, encoding='utf-8') as stream:
        text = stream.read()
    body = '\n'.join('' if packs.is_directive(line) else line for line in text.split('\n'))
    try:
        documents = kernel_yaml.load_all(f'{section}:\n' + body, schema='strict')
    except ValueError as error:
        line = getattr(error, 'line', None)
        out.append(Violation(_rel(root, pack), line - 1 if isinstance(line, int) else 1, 0, RULE_PACK_YAML,
                             f'пачка — не строгий YAML: {getattr(error, "reason", None) or error}'))
        return
    items = documents[0].get(section) if len(documents) == 1 and isinstance(documents[0], dict) else None
    good = items is None or (isinstance(items, list) and all(
        isinstance(item, dict) and isinstance(item.get('tool'), str) if section == 'tools' else isinstance(item, str)
        for item in items))
    if not good:
        out.append(Violation(_rel(root, pack), 1, 0, RULE_PACK_YAML,
                             f'пачка секции {section}: — блочный список ' +
                             ('прав с «tool»' if section == 'tools' else 'имён тулов')))


def check_pack_yaml(root, units):
    out = []
    seen = set()
    pending = [(path, number, directive, section) for path, number, directive, section in _directives(root)
               if section is not None]
    while pending:
        path, number, directive, section = pending.pop()
        if section not in packs.SECTIONS:
            out.append(Violation(_rel(root, path), number, 0, RULE_PACK_YAML,
                                 f'пачка {directive} стоит под «{section}»: пачки — только в секциях tools: и deny:'))
            continue
        pack = _pack_path(os.path.dirname(path), directive)
        if (pack, section) in seen:
            continue
        seen.add((pack, section))
        try:
            _drive(f'@{directive}', os.path.dirname(path))
        except IncludeError as error:
            out.append(Violation(_rel(root, path), number, 0, RULE_PACK_YAML, f'пачка не читается: {error}'))
            continue
        _check_alone(root, pack, section, out)
        with open(pack, encoding='utf-8') as stream:
            for nested_number, line in enumerate(stream.read().split('\n'), 1):
                if packs.is_directive(line):
                    pending.append((pack, nested_number, line.rstrip()[1:], section))
    return sorted(set(out), key=lambda item: (item.rel, item.line))


def check_duplicates(root, units):
    out = []
    for path in rights_files(root):
        if not path.endswith('.md'):
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        for part in _rights_parts(path, text):
            section, granted = None, {}
            for number, line in _expand_numbered(path, part, []):
                key = _KEY.match(line)
                if key:
                    section = key.group(1)
                    continue
                grant = _GRANT.match(line)
                if section == 'tools' and grant:
                    tool = grant.group(1)
                    if tool in granted:
                        out.append(Violation(_rel(root, path), number, 0, RULE_DUPLICATE,
                                             f'второе право на {tool} (первое — строка {granted[tool]}): права на '
                                             f'один тул пересекаются по «И» — право сужается'))
                    else:
                        granted[tool] = number
    return out


RULE_PACK_DIRECTIVE = Rule('rights_pack_directive', SRC_PACKS, MODULE_AREAS,
                           'включение в шапке роли или в блоке tool-grants — не отдельной строкой «@путь»',
                           lambda unit: [])
RULE_PACK_SOURCE = Rule('rights_pack_source', SRC_PACKS, MODULE_AREAS,
                        'пачка прав не из своего модуля и не из критического', lambda unit: [])
RULE_PACK_YAML = Rule('rights_pack_yaml', SRC_PACKS, MODULE_AREAS,
                      'пачка прав не читается сама по себе (нет файла, цикл, не строгий YAML, не та секция)',
                      lambda unit: [])
RULE_DUPLICATE = Rule('duplicate_tool_right', SRC_PACKS + '; повтор тула в одном файле — отказ (В5)', MODULE_AREAS,
                      'два права на один тул в одном файле прав (с развёрнутыми пачками)', lambda unit: [])


RULES = []
REPO_RULES = [(RULE_RIGHTS, check_rights), (RULE_TWINS, check_twins), (RULE_CONVENTION, check_convention),
              (RULE_PACK_DIRECTIVE, check_pack_directives), (RULE_PACK_SOURCE, check_pack_sources),
              (RULE_PACK_YAML, check_pack_yaml), (RULE_DUPLICATE, check_duplicates)]
