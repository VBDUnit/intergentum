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
  кроме верхних ролей из данных; роль, создающая агентов, может им писать; роль исполнителя имеет `finish_task`. Данные —
  `tools/lint/data/role_convention.toml`. Каждый файл роли судится сам по себе: права доп-ролей выбирает создатель
  агента во время работы, линтер их не видит. Отказ: у правила есть точная форма без ложных срабатываний.

Имя опознаётся целым словом: `const.true` — да, `const.trueish` и `xconst.true` — нет. Политики модулей (деревья отбора,
а не права) правило не смотрит."""
import os
import re
import tomllib

from kernel.lib.strict_yaml import StrictYamlError, loads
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
    out = []
    for path in rights_files(root):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        out.extend(Violation(rel, line, col, RULE_RIGHTS, f'{name}: {names[name]}')
                   for line, col, name in find(rights_text(path, text), names))
    return out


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
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        granted = {}
        for number, line in enumerate(rights_text(path, text).splitlines(), 1):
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
CONVENTION_KEYS = ('top_roles', 'terminal_roles', 'no_finish_roles', 'parent_tools', 'child_tools', 'spawn_tools', 'finish_tools',
                   'help_tools')
#: Ключ верхнего уровня шапки роли (`name:`, `tools:`, `deny:` …) и элемент списка запретов `- <тул>`.
_KEY = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*):(.*)$')
_DENIED = re.compile(r'^\s*-\s*([A-Za-z0-9_]+)\s*$')


def read_convention(path=CONVENTION_FILE):
    """Данные конвенции → `{ключ: кортеж имён}`; нет ключа или не список строк — `ValueError` с путём."""
    with open(path, 'rb') as stream:
        raw = tomllib.load(stream)
    out = {}
    for key in CONVENTION_KEYS:
        value = raw.get(key, []) if key in ('terminal_roles', 'no_finish_roles') else raw.get(key)
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f'{path}: {key} — список непустых строк, получено {value!r}')
        out[key] = tuple(value)
    return out


def role_header(text):
    """Шапка файла роли → `(имя, строка имени, права, запреты)` или `None`, если шапки нет. Права — элементы
    `- tool: <имя>` секции `tools:`, запреты — `- <имя>` (или `- tool: <имя>`) секции `deny:`."""
    lines = text.split('\n')
    if not lines or lines[0].strip() != '---':
        return None
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
    if end is None:
        return None
    name, name_line, section = None, 1, None
    granted, denied = set(), set()
    for number in range(1, end):
        line = lines[number]
        key = _KEY.match(line)
        if key:
            section = key.group(1)
            if section == 'name':
                name, name_line = key.group(2).strip().strip('"\''), number + 1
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
            header = role_header(stream.read())
        if header is None:
            continue
        name, line, granted, denied = header
        granted -= denied
        gaps = []
        for tool in rule['help_tools']:
            if tool not in granted:
                gaps.append(f'нет права читать справку через {tool}')
        if name not in (*rule['top_roles'], *rule['terminal_roles']) and not granted & set(rule['parent_tools']):
            gaps.append(f'нет права узнать родителя ({", ".join(rule["parent_tools"])})')
        spawns = sorted(granted & set(rule['spawn_tools']))
        if spawns and not granted & set(rule['child_tools']):
            gaps.append(f'создаёт агентов ({", ".join(spawns)}), но не может им писать ({", ".join(rule["child_tools"])})')
        if name in rule['no_finish_roles']:
            if (granted | denied) & set(rule['finish_tools']):
                gaps.append('постоянная роль опускает право на завершение и его наследуемый запрет')
        elif not granted & set(rule['finish_tools']):
            gaps.append(f'нет права завершить задачу ({", ".join(rule["finish_tools"])})')
        if gaps:
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            out.append(Violation(rel, line, 0, RULE_CONVENTION, f'роль {name}: {"; ".join(gaps)}'))
    return out


RULE_CONVENTION = Rule('role_convention', SRC_CONVENTION, MODULE_AREAS,
                       'роль вне конвенции ролей: вопросы идут вверх по лестнице, создавший агентов пишет им, '
                       'задача завершается finish_task, есть доступ к справке тулов', lambda unit: [])

# --- повтор тула в одном файле прав (канон v26.178; решение владельца 04.11, В5 — отказ) ---

SRC_DUPLICATE = ('канон v26.178 (арх ролей, Grant-API): два права на один тул в одной ленте распознаватель пересекает '
                 'по «И» — право молча сужается; повтор тула в одном файле прав — отказ (решение владельца 04.11, В5)')
_FENCES = ('```', '~~~')
GRANTS_LABEL = 'tool-grants'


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
                width = len(stripped) - len(stripped.lstrip(opener[0]))
                fence = opener[0] * width
                current = [] if stripped[width:].strip() == GRANTS_LABEL else None
            continue
        if stripped.startswith(fence) and not stripped.lstrip(fence[0]):
            if current is not None:
                out.append(current)
            fence = current = None
        elif current is not None:
            current.append((number, line))
    if current is not None:
        out.append(current)
    return out


def _rights_parts(path, text):
    """Части файла прав: шапка роли (файл в `.roles`) и блоки `tool-grants` навыка — списки `[(номер, строка)]`."""
    parts = []
    header = _header_lines(text)
    if header is not None and os.sep + '.roles' + os.sep in path:
        parts.append(header)
    parts.extend(_grants_blocks(text))
    return parts


def dynamic_grants_line(block):
    content = [(number, line.strip()) for number, line in block if line.strip()]
    if len(content) == 1 and content[0][1] == '{{skill.grants}}':
        return content[0][0]
    return None


def check_dynamic_skill_rights(root, units):
    """Статический аудит отмечает динамические декларации, не запуская их поставщика."""
    out = []
    for path in rights_files(root):
        if os.path.basename(path) != 'SKILL.md':
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        for block in _grants_blocks(text):
            line = dynamic_grants_line(block)
            if line is not None:
                out.append(Violation(rel, line, 0, RULE_DYNAMIC_SKILL_RIGHTS,
                                     'права определяются при загрузке, полный набор статически неизвестен'))
    return out


RULE_DYNAMIC_SKILL_RIGHTS = Rule('dynamic_skill_rights', 'ТЗ на динамические навыки', MODULE_AREAS,
                                 'права навыка определяются при загрузке', lambda unit: [], level=LEVEL_HINT)


def check_duplicates(root, units):
    out = []
    for path in rights_files(root):
        if not path.endswith('.md'):
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        for part in _rights_parts(path, text):
            section, granted = None, {}
            for number, line in part:
                key = _KEY.match(line)
                if key:
                    section = key.group(1)
                    continue
                grant = _GRANT.match(line)
                if section == 'tools' and grant:
                    tool = grant.group(1)
                    if tool in granted:
                        out.append(Violation(rel, number, 0, RULE_DUPLICATE,
                                             f'второе право на {tool} (первое — строка {granted[tool]}): права на '
                                             f'один тул пересекаются по «И» — право сужается'))
                    else:
                        granted[tool] = number
    return out


RULE_DUPLICATE = Rule('duplicate_tool_right', SRC_DUPLICATE, MODULE_AREAS,
                      'два права на один тул в одном файле прав (шапка роли, блок tool-grants навыка)', lambda unit: [])


# --- право ссылается на роль или навык, которых нет (решение владельца 06.11, снос ролей-операторов) ---

SRC_UNKNOWN = ('решение владельца 06.11 (снос ролей-операторов): право на создание агента или графа и на load_skill '
               'перечисляет только роли и навыки, которые есть в репозитории; иначе модель зовёт пустоту')
#: Тулы, в правах которых перечни значений — имена ролей или навыков.
_NAMING_TOOLS = re.compile(r'^(create_agent\w*|static_graph\w*|graph_io\w*|load_skill)$')
#: Контекст перечня (аргумент права или ключ `dict.value_asserts`) → что в нём перечислено.
_ROLE_KEYS = frozenset(('role', 'roles', 'additional_roles'))
_SKILL_KEYS = frozenset(('skill_name', 'skill', 'skills'))
#: Аргумент права (`      role:`) и ключ поддерева (`key: role`).
_ARGUMENT = re.compile(r'^ {6}([A-Za-z_][A-Za-z0-9_]*):\s*$')
_SUBKEY = re.compile(r'^\s*(?:-\s*)?key:\s*["\']?([A-Za-z_][A-Za-z0-9_]*)["\']?\s*$')
_VALUES = re.compile(r'^\s*(?:-\s*)?values:\s*\[(.*)$')


def known_names(root):
    """Имена ролей (`name:` шапок `.roles/*.md`) и навыков (папки `.skills/<имя>/SKILL.md`) — в нижнем регистре."""
    roles, skills = set(), set()
    for path in role_files(root):
        with open(path, encoding='utf-8') as stream:
            header = role_header(stream.read())
        if header is not None and header[0]:
            roles.add(header[0].lower())
    base = os.path.join(root, 'modules')
    if os.path.isdir(base):
        for module in sorted(os.listdir(base)):
            top = os.path.join(base, module, '.skills')
            if os.path.isdir(top):
                skills.update(name.lower() for name in os.listdir(top)
                              if os.path.isfile(os.path.join(top, name, 'SKILL.md')))
    return roles, skills


def _flow_items(text):
    """Содержимое `[a, "b", c]` без скобок → имена (кавычки и пробелы сняты, пустые — пропущены)."""
    return [item.strip().strip('"\'').strip() for item in text.split(',') if item.strip().strip('"\'').strip()]


def named_values(part):
    """Части файла прав → `[(номер строки, тул, контекст, имя)]` для перечней в правах тулов `_NAMING_TOOLS`.
    Контекст — ближайший ключ поддерева `key: …` после начала аргумента, иначе имя аргумента."""
    out = []
    tool = argument = subkey = None
    pending = None                                    # (номер, контекст, накопленный текст) многострочного перечня
    for number, line in part:
        if pending is not None:
            start, context, text = pending
            text += ' ' + line.strip()
            if ']' in text:
                out.extend((start, tool, context, name) for name in _flow_items(text.split(']', 1)[0]))
                pending = None
            else:
                pending = (start, context, text)
            continue
        grant = _GRANT.match(line)
        if grant:
            tool, argument, subkey = grant.group(1), None, None
            continue
        if tool is None or not _NAMING_TOOLS.match(tool):
            continue
        match = _ARGUMENT.match(line)
        if match:
            argument, subkey = match.group(1), None
            continue
        match = _SUBKEY.match(line)
        if match:
            subkey = match.group(1)
            continue
        match = _VALUES.match(line)
        if match:
            context = subkey or argument
            rest = match.group(1)
            if ']' in rest:
                out.extend((number, tool, context, name) for name in _flow_items(rest.split(']', 1)[0]))
            else:
                pending = (number, context, rest)
    return out


def check_unknown_names(root, units):
    roles, skills = known_names(root)
    out = []
    for path in rights_files(root):
        if not path.endswith('.md'):
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        for part in _rights_parts(path, text):
            for number, tool, context, name in named_values(part):
                if tool == 'load_skill' or context in _SKILL_KEYS:
                    if name.lower() not in skills:
                        out.append(Violation(rel, number, 0, RULE_UNKNOWN, f'{tool}: навыка «{name}» нет'))
                elif context in _ROLE_KEYS and name.lower() not in roles:
                    out.append(Violation(rel, number, 0, RULE_UNKNOWN, f'{tool}.{context}: роли «{name}» нет'))
    return out


RULE_UNKNOWN = Rule('unknown_role_or_skill_in_rights', SRC_UNKNOWN, MODULE_AREAS,
                    'право перечисляет роль или навык, которых нет в репозитории', lambda unit: [])


# --- явная инструкция завершиться (решение владельца 17.11) ---

FINISH_INSTRUCTION = '*Important!* At the end run the tool **finish_task** with the answer'
SRC_FINISH = ('решение владельца 17.11.2026: docs_ru/dev/TZ/TZ_role_finish_instruction_17_11.md; '
              'навык roles §8; concept_110 §11: роль с finish_task явно велит вызвать тул в конце работы')
_LOD_MARKER = re.compile(r'\{\{#lod\}\}|\{\{/lod\}\}')
_CODE_FENCE = re.compile(r'^\s*(`{3,}|~{3,})')


def permanent_prose(text):
    """Проза без комментариев, цитат, кода и любых веток LOD: стоп-инструкция не должна исчезать при сжатии роли."""
    text = re.sub(r'<!--[\s\S]*?(?:-->|\Z)', '', text)
    depth, fence = 0, None
    for line in text.splitlines():
        marker = _CODE_FENCE.match(line)
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                fence = None
            continue
        if line.lstrip().startswith('>'):
            continue
        if depth == 0 and marker:
            fence = marker.group(1)
            continue
        visible, start = [], 0
        for match in _LOD_MARKER.finditer(line):
            if depth == 0:
                visible.append(line[start:match.start()])
            depth += 1 if match.group() == '{{#lod}}' else -1
            depth = max(0, depth)
            start = match.end()
        if depth == 0:
            visible.append(line[start:])
        line = ''.join(visible)
        yield line


def check_finish_instruction(root, units):
    out = []
    for path in role_files(root):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        lines = text.split('\n')
        try:
            if lines[0].strip() != '---':
                raise ValueError('нет YAML-шапки роли')
            end = next(index for index in range(1, len(lines)) if lines[index].strip() == '---')
            [header] = loads('\n'.join(lines[1:end]))
            if not isinstance(header, dict):
                raise ValueError('шапка роли — отображение')
            tools = header.get('tools') or []
            if not isinstance(tools, list) or any(not isinstance(right, dict) for right in tools):
                raise ValueError('tools — список прав')
            granted = any(str(right.get('tool', '')).casefold() == 'finish_task' and not right.get('deny')
                          for right in tools)
            denied = {str(name).casefold() for name in header.get('deny') or ()}
            if not granted or denied & {'finish_task', '*'}:
                continue
            prose = '\n'.join(lines[end + 1:])
            if not any(line.strip().startswith(FINISH_INSTRUCTION) and
                       (len(line.strip()) == len(FINISH_INSTRUCTION) or
                        not line.strip()[len(FINISH_INSTRUCTION)].isalnum()) for line in permanent_prose(prose)):
                out.append(Violation(rel, end + 2, 0, RULE_FINISH,
                                     f'есть право на finish_task, но нет постоянной инструкции «{FINISH_INSTRUCTION} …»'))
        except (StrictYamlError, ValueError, StopIteration) as error:
            out.append(Violation(rel, 1, 0, RULE_FINISH, f'инструкция завершения не проверена: {error}'))
    return out


RULE_FINISH = Rule('role_finish_instruction', SRC_FINISH, MODULE_AREAS,
                   'роль с правом finish_task без явной выделенной инструкции вызвать этот тул в конце работы',
                   lambda unit: [])


RULE_ATTACHMENTS = Rule('attachment_constraint_in_grant', 'решение владельца 05.12, трасса dill',
                        MODULE_AREAS, 'право на создание агента или завершение задачи явно ограничивает attachments',
                        lambda unit: [])
_ATTACHMENT_TOOLS = frozenset(('create_agent', 'spawn_agent', 'finish_task'))


def has_constraint_tree(spec):
    """В описании аргумента есть текст одного дерева с корневым утверждением."""
    source = spec.get('constraint') if isinstance(spec, dict) else None
    if not isinstance(source, str) or not source.strip():
        return False
    try:
        roots = loads(source)
    except StrictYamlError:
        return False
    if len(roots) != 1 or not isinstance(roots[0], dict):
        return False
    assertion = roots[0].get('assert')
    return isinstance(assertion, str) and bool(assertion.strip())


def check_attachment_constraints(root, units):
    out = []
    skills = (path for path in rights_files(root) if os.path.basename(path) == 'SKILL.md'
              and os.path.basename(os.path.dirname(os.path.dirname(path))) == '.skills')
    for path in [*role_files(root), *skills]:
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        parts = _grants_blocks(text) if os.path.basename(path) == 'SKILL.md' else [_header_lines(text)]
        for part in parts:
            if not part or dynamic_grants_line(part):
                continue
            try:
                documents = loads('\n'.join(line for _, line in part))
            except StrictYamlError as error:
                out.append(Violation(rel, part[0][0], 0, RULE_ATTACHMENTS, f'не удалось разобрать права: {error}'))
                continue
            for doc in documents:
                if not isinstance(doc, dict) or not isinstance(doc.get('tools'), list):
                    continue
                rows = [(number, match.group(1)) for number, line in part if (match := _GRANT.match(line))]
                for index, right in enumerate(doc['tools']):
                    if not isinstance(right, dict) or str(right.get('tool')).casefold() not in _ATTACHMENT_TOOLS:
                        continue
                    arguments = right.get('arguments')
                    spec = arguments.get('attachments') if isinstance(arguments, dict) else None
                    if not has_constraint_tree(spec):
                        line = rows[index][0] if index < len(rows) and rows[index][1] == right['tool'] else part[0][0]
                        out.append(Violation(rel, line, 0, RULE_ATTACHMENTS,
                                             f'право №{index + 1} на {right["tool"]}: требуется дерево утверждения '
                                             'в arguments.attachments.constraint'))
    return out


RULES = []
REPO_RULES = [(RULE_RIGHTS, check_rights), (RULE_TWINS, check_twins), (RULE_CONVENTION, check_convention),
              (RULE_DUPLICATE, check_duplicates), (RULE_UNKNOWN, check_unknown_names),
              (RULE_ATTACHMENTS, check_attachment_constraints), (RULE_FINISH, check_finish_instruction), (RULE_DYNAMIC_SKILL_RIGHTS, check_dynamic_skill_rights)]
