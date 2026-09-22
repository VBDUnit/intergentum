# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глоссарий имён системы: реестр всех именованных сущностей, собранный из документов и кода.

Зачем: плашка дисциплины п.11 — «имена по файлам, не по памяти». Чтобы это правило можно было
соблюдать, имя должно быть где-то перечислено; иначе «по файлам» означает «грепни весь канон и надейся».
Глоссарий — это место. Он же — вход для двух правил линтера имён событий (`linters` §5.4): они читают
машинный `glossary.toml`, а не документы (правила линтера в рантайме канон не читают).

Что глоссарий НЕ делает: не переименовывает, не нормализует, не решает конфликты (показывает их
разделом «Конфликты» — решает вердикт архитектора), не парсит прозу. Источник имени — только обратные
кавычки и таблицы: имя, которое автор дока не выделил кавычками, для реестра не существует, и это
честнее, чем угадывать по прозе.

Два выхода: `GLOSSARY.md` — для людей, `glossary.toml` — для инструментов. Пишет их один генератор,
поэтому они не расходятся.
"""
import ast
import os
import re

#: Классовые постфиксы: ими заканчиваются имена функций ядра и имена типов событий.
POSTFIXES = ('_long_atomic', '_non_atomic', '_atomic', '_async')
#: Глаголы мутации: операция ядра с таким глаголом рождает пару производных событий before_/after_
#: (`050` §2). Список — из имён операций в каноне, не из общих соображений.
MUTATION_VERBS = (
    'add', 'remove', 'replace', 'create', 'delete', 'set', 'register', 'unregister',
    'shadow', 'unshadow', 'insert', 'clear', 'update', 'move', 'rename', 'load', 'unload',
)

#: Всё, что вынимается из текста, — в обратных кавычках; больше нигде имён не ищем.
BACKTICKED = re.compile(r'`([^`\n]+)`')
#: Заголовок раздела арх-дока модуля: `## 10. Акты…` — по номеру раздела находим нужный источник.
SECTION = re.compile(r'^## (\d+[а-я]?)\.', re.MULTILINE)
#: Подзаголовок тула в §7: `#### `send_message``. Имя тула стоит ИМЕННО здесь; таблицы в том же
#: разделе описывают аргументы тула, и первая колонка там — имя аргумента, а не имя тула.
TOOL_HEADING = re.compile(r'^#{3,4}\s+`([^`]+)`', re.MULTILINE)

CANON = os.path.join('docs_ru', 'canon')
KERNEL_DOCS = os.path.join(CANON, 'architecture', 'kernel')
MODULE_DOCS = os.path.join(CANON, 'architecture', 'modules')


def _is_name(token):
    """Токен похож на имя сущности, а не на кусок прозы, шаблон или обрубок.

    Со звёздочкой (`block.*`, `kernel_create_*`) — это семейство имён в доке, а не имя: в реестр такие
    не идут, иначе линтер начнёт сверять литералы с шаблоном и «находить» несуществующие сущности.
    """
    if not token or '*' in token or token.endswith('_'):
        return False
    return bool(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]*', token))


def _postfix(name):
    for suffix in POSTFIXES:
        if name.endswith(suffix):
            return suffix
    return None


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def _sections(text):
    """Разделы арх-дока модуля: {'10': 'текст раздела', ...}."""
    out = {}
    marks = list(SECTION.finditer(text))
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out[mark.group(1)] = text[mark.start():end]
    return out


def _table_names(text):
    """Имена из ПЕРВОЙ колонки таблиц раздела: там стоит сущность, в остальных — её описание.

    Без этого в реестр едут имена аргументов, диапазоны и куски прозы из соседних колонок: раздел
    «Тулы» арх-дока перечисляет не только тулы, но и всё, чем они параметризуются.
    """
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('|') or set(line) <= set('|-: '):
            continue
        cells = line.split('|')
        if len(cells) < 3:
            continue
        for raw in BACKTICKED.findall(cells[1]):
            token = raw.split('(')[0].strip().strip('.,;:')
            token = token.replace('[', '').replace(']', '')     # `[generation].chunk_tokens` -> generation.chunk_tokens
            if _is_name(token):
                yield token


def _tokens(text):
    """Имена в обратных кавычках; из `f(x)` и `a.b(…)` берём имя без хвоста вызова."""
    for raw in BACKTICKED.findall(text):
        token = raw.split('(')[0].strip().strip('.,;:')
        if _is_name(token):
            yield token


class Entry:
    """Одно имя реестра: где названо в доках и где реализовано в коде."""

    def __init__(self, name, kind, doc=None):
        self.name = name
        self.kind = kind
        self.docs = set()
        self.code = set()
        self.note = ''
        if doc:
            self.docs.add(doc)

    @property
    def doc_text(self):
        return ', '.join(sorted(self.docs)) or '—'

    @property
    def code_text(self):
        return ', '.join(sorted(self.code)) or '—'


class Glossary:
    """Собранные имена по видам плюс конфликты, которые видно только при сборке."""

    def __init__(self):
        self.by_kind = {}
        self.conflicts = []

    def add(self, kind, name, doc=None, code=None):
        entries = self.by_kind.setdefault(kind, {})
        entry = entries.get(name)
        if entry is None:
            entry = entries[name] = Entry(name, kind)
        if doc:
            entry.docs.add(doc)
        if code:
            entry.code.add(code)
        return entry

    def names(self, kind):
        return sorted(self.by_kind.get(kind, {}))

    def count(self, kind):
        return len(self.by_kind.get(kind, {}))


# ---------- источники: таблица данными, как правила линтера ----------

def _canon_docs(root):
    """Документы, где названы имена ядра: весь канон плюс каталог событий (там имена операций живут

    в колонке «эмитент» — это те же канонические имена, просто документ ещё в `dev/`).
    """
    for dirpath, _, filenames in os.walk(os.path.join(root, CANON)):
        for name in sorted(filenames):
            if name.endswith('.md'):
                yield os.path.join(dirpath, name)
    catalog = os.path.join(root, 'docs_ru', 'dev', 'events_catalog_scopes.md')
    if os.path.exists(catalog):
        yield catalog


def _collect_kernel_names(glossary, root):
    """Функции и классы ядра: имя ядра узнаётся по префиксу, а не по разделу документа."""
    for path in _canon_docs(root):
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            for token in _tokens(_read(path)):
                if token.startswith('kernel_') and '.' not in token:
                    entry = glossary.add('kernel_function', token, doc=rel)
                    if _postfix(token) is None:
                        entry.note = 'без классового постфикса'
                elif re.fullmatch(r'Kernel[A-Za-z0-9_]+', token):
                    glossary.add('kernel_class', token, doc=rel)
                elif token.startswith(('before_kernel_', 'after_kernel_')):
                    glossary.add('event_derived', token, doc=rel)


#: Документы, где живут имена смысловых событий. В остальном каноне токен с постфиксом — это чаще
#: функция модуля или кусок правила имён, а не событие; собирать их оттуда значит собирать мусор.
EVENT_DOCS = (
    os.path.join(KERNEL_DOCS, 'architecture_050_events.md'),
    os.path.join(CANON, 'concept', 'kernel', 'concept_050_events.md'),
    os.path.join('docs_ru', 'dev', 'events_catalog_scopes.md'),
)


def _collect_semantic_events(glossary, root):
    """Смысловые события: имя с постфиксом скоупа, не производное и не функция ядра."""
    for path in EVENT_DOCS:
        full = os.path.join(root, path)
        if not os.path.exists(full):
            continue
        rel = path.replace(os.sep, '/')
        for token in _tokens(_read(full)):
            if token.startswith(('kernel_', 'before_', 'after_')) or '.' in token:
                continue
            if not token.islower() or _postfix(token) is None:
                continue
            if token in POSTFIXES:                      # голый постфикс — часть правила имён, не имя
                continue
            if token[0] == '_':
                continue
            glossary.add('event_semantic', token, doc=rel)


def _collect_dotted(glossary, root, path, kind, sections=None):
    """Точечные имена (акты, утверждения, ключи меты, коды оповещений) из файла или его разделов."""
    full = os.path.join(root, path)
    if not os.path.exists(full):
        return
    rel = path.replace(os.sep, '/')
    text = _read(full)
    chunks = [text] if sections is None else [_sections(text).get(s, '') for s in sections]
    for chunk in chunks:
        for token in _tokens(chunk):
            if '.' in token and token.islower() and not token.startswith('kernel_'):
                glossary.add(kind, token, doc=rel)


def _collect_module_docs(glossary, root):
    """Арх-доки модулей: имя вида берётся из НОМЕРА раздела — регламент структуры арх-дока."""
    folder = os.path.join(root, MODULE_DOCS)
    if not os.path.isdir(folder):
        return
    for name in sorted(os.listdir(folder)):
        if not name.startswith('architecture_module_') or not name.endswith('.md'):
            continue
        rel = os.path.join(MODULE_DOCS, name).replace(os.sep, '/')
        glossary.add('module', name[len('architecture_module_'):-len('.md')], doc=rel)
        sections = _sections(_read(os.path.join(folder, name)))
        # Номер раздела -> вид имени: раскладка арх-дока модуля задана регламентом его структуры.
        # `table_only` — раздел перечисляет сущности таблицей, и имя стоит в первой колонке.
        for number, kind, dotted_only, table_only in (
            # тулы — из подзаголовков `#### `имя`` (TOOL_HEADING), остальное — из первой колонки таблиц
            ('7', 'tool', False, True),
            ('9', 'effector', False, True),
            ('10', 'act', True, True),
            ('11', 'assertion', True, True), ('13', 'setting', True, True),
            ('14а', 'notification', True, True), ('15', 'meta_key', True, True),
            ('16', 'event_module', False, True),
        ):
            chunk = sections.get(number, '')
            if kind == 'tool':
                source = (m.split('(')[0].strip() for m in TOOL_HEADING.findall(chunk))
            else:
                source = _table_names(chunk) if table_only else _tokens(chunk)
            for token in source:
                dotted = '.' in token
                if dotted_only and not dotted:
                    continue
                if not dotted_only and dotted:
                    continue
                if token.startswith('kernel_') or not token.islower():
                    continue
                if kind == 'event_module' and _postfix(token) is None:
                    continue
                if kind == 'effector' and not token.startswith(
                        ('decode', 'encode', 'analyz', 'convert', 'process', 'generat', 'extract', 'get_')):
                    continue
                glossary.add(kind, token, doc=rel)


def _collect_derived_events(glossary):
    """Производные события выводятся из операций ядра, а не перечисляются руками (`050` §2)."""
    for name in glossary.names('kernel_function'):
        postfix = _postfix(name)
        if postfix is None:
            continue
        verb = name[len('kernel_'):].split('_')[0]
        if verb not in MUTATION_VERBS:
            continue
        for prefix in ('before_', 'after_'):
            entry = glossary.add('event_derived', prefix + name)
            entry.note = f'выведено из {name}'


def _collect_code(glossary, root):
    """Код: определения функций и классов в областях системы — вторая половина строки реестра."""
    for area in ('kernel', 'sync', 'modules'):
        base = os.path.join(root, area)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != '__pycache__']
            for name in sorted(filenames):
                if not name.endswith('.py'):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root).replace(os.sep, '/')
                tree = ast.parse(_read(path), filename=rel)
                for node in ast.walk(tree):
                    where = f'{rel}:{getattr(node, "lineno", 0)}'
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('kernel_'):
                        glossary.add('kernel_function', node.name, code=where)
                    elif isinstance(node, ast.ClassDef) and node.name.startswith('Kernel'):
                        glossary.add('kernel_class', node.name, code=where)


def _find_conflicts(glossary):
    """Конфликты не чинятся генератором — они показываются; решает вердикт архитектора."""
    seen = {}
    for kind, entries in glossary.by_kind.items():
        for name in entries:
            seen.setdefault(name, []).append(kind)
    for name, kinds in sorted(seen.items()):
        if len(kinds) > 1:
            glossary.conflicts.append(f'`{name}` — одно имя в разных видах: {", ".join(sorted(kinds))}')

    for name, entry in sorted(glossary.by_kind.get('kernel_function', {}).items()):
        if entry.note:
            glossary.conflicts.append(f'`{name}` — функция ядра {entry.note} (`000`: таких не существует)')
        if entry.code and not entry.docs:
            glossary.conflicts.append(f'`{name}` — есть в коде ({entry.code_text}), нет в доках')

    effectors = glossary.by_kind.get('effector', {})
    for name in sorted(effectors):
        for prefix, other in (('decode_', 'decoder_'), ('encode_', 'encoder_')):
            if name.startswith(prefix):
                twin = other + name[len(prefix):]
                if twin in effectors:
                    glossary.conflicts.append(
                        f'`{name}` и `{twin}` — две формы имени эффектора; конвенция ждёт вердикта '
                        f'(генеральный план §10 п.3)')


# ---------- запись ----------

KIND_TITLES = (
    ('kernel_function', 'Функции ядра', 'имя несёт класс операции: `kernel_<смысл>_<класс>`'),
    ('kernel_class', 'Классы ядра', 'префикс `Kernel` — привилегия ядра'),
    ('act', 'Акты внешнего взаимодействия', '`домен.объект.операция`'),
    ('assertion', 'Утверждения', '`<неймспейс>.<проверка>`'),
    ('effector', 'Эффекторы', 'конвенция имени ждёт вердикта — обе формы попадают как найдены'),
    ('tool', 'Тулы', 'имена, которыми агент зовёт действие из ленты'),
    ('event_semantic', 'События смысловые', 'постфикс скоупа — руками, каталог `events_catalog_scopes.md`'),
    ('event_derived', 'События производные', 'выводятся из мутирующих операций ядра'),
    ('event_module', 'События модулей', 'из §16 арх-доков модулей'),
    ('meta_key', 'Ключи меты', 'из `concept_120` и §15 арх-доков'),
    ('setting', 'Настройки', 'из §13 арх-доков модулей'),
    ('notification', 'Оповещения', 'коды из §14а арх-доков модулей'),
    ('module', 'Модули', 'канонические имена по именам арх-доков'),
)


def _write_md(glossary, path):
    lines = [
        '# Глоссарий имён системы (генерируется `tools/registries/glossary.py`; руками не править)', '',
        'Источник имени — обратные кавычки в канонических документах и определения в коде. Имя, которое '
        'не выделено кавычками, в реестр не попадает: угадывать по прозе генератор не умеет и не должен.',
        '', '| Вид | Имён |', '|---|---|',
    ]
    for kind, title, _ in KIND_TITLES:
        lines.append(f'| {title} | {glossary.count(kind)} |')
    lines.append(f'| **Конфликты** | **{len(glossary.conflicts)}** |')

    for kind, title, note in KIND_TITLES:
        entries = glossary.by_kind.get(kind, {})
        lines += ['', f'## {title}', '', f'_{note}_', '', '| Имя | Док | Код | Примечание |', '|---|---|---|---|']
        if not entries:
            lines.append('| — | — | — | пока пусто |')
        for name in sorted(entries):
            entry = entries[name]
            lines.append(f'| `{name}` | {entry.doc_text} | {entry.code_text} | {entry.note} |')

    lines += ['', '## Конфликты', '',
              'Конфликт — не ошибка сборки: реестр обязан собраться всегда. Это список мест, где имя '
              'требует вердикта архитектора.', '']
    if glossary.conflicts:
        lines += [f'- {line}' for line in glossary.conflicts]
    else:
        lines.append('- нет')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def _toml_string(value):
    """Строка TOML: наши имена безопасны, но экранирование всё равно честное, а не «и так сойдёт»."""
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _write_toml(glossary, path):
    lines = ['# Машинный глоссарий: его читают инструменты (линтер имён событий).',
             '# Генерируется вместе с GLOSSARY.md; руками не править.', '']
    for kind, _, _ in KIND_TITLES:
        names = glossary.names(kind)
        lines.append(f'{kind} = [')
        lines += [f'    {_toml_string(name)},' for name in names]
        lines += [']', '']
    lines += ['[counts]'] + [f'{kind} = {glossary.count(kind)}' for kind, _, _ in KIND_TITLES]
    lines += ['conflicts = %d' % len(glossary.conflicts)]
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def update(root: str) -> str:
    glossary = Glossary()
    _collect_kernel_names(glossary, root)
    _collect_module_docs(glossary, root)
    _collect_dotted(glossary, root, os.path.join(KERNEL_DOCS, 'architecture_041_builtin_acts.md'), 'act')
    _collect_dotted(glossary, root, os.path.join(KERNEL_DOCS, 'architecture_042_builtin_assertions.md'), 'assertion')
    _collect_dotted(glossary, root, os.path.join(CANON, 'concept', 'kernel', 'concept_120_meta_keys_registry.md'),
                    'meta_key')
    _collect_semantic_events(glossary, root)
    _collect_derived_events(glossary)
    _collect_code(glossary, root)
    _find_conflicts(glossary)

    out_dir = os.path.join(root, 'docs_ru', 'dev', 'registries')
    os.makedirs(out_dir, exist_ok=True)
    out_md = os.path.join(out_dir, 'GLOSSARY.md')
    _write_md(glossary, out_md)
    _write_toml(glossary, os.path.join(out_dir, 'glossary.toml'))
    return out_md
