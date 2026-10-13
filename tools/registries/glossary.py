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

#: Маркеры сноса: имя в одном предложении с любым из них — упоминание СНЕСЁННОГО, а не сущность.
#: Вердикт архитектора (ревизия захода 03): так в каноне помечены `kernel_get_feed_generation`
#: («отвергнут»), `kernel_substitute_global_variables` («УДАЛЁНА»), `kernel_take_snapshot`
#: («не существуют»). Список — данными, рядом с глаголами мутации, и пополняется так же.
REMOVAL_MARKERS = ('отвергнут', 'отвергнута', 'удалён', 'удалена', 'удален', 'не существ',
                   'снесён', 'снесен', 'снесена', 'снята', 'снят ')
#: Единичные метки архитектора: пишутся как имя, но именем не являются. Стоп-список — поимённый,
#: чтобы случайный `kernel_<слово>` в прозе не выпал из реестра молча.
SINGLE_LABELS = frozenset(('kernel_review',))
#: Где объявлены переменные ядерного сегмента: раздел менеджера глобальных переменных `040` §5 целиком
#: (`kernel_pause` — §5.1, `kernel_language` — §5.4). У переменных классовых постфиксов нет, и требовать их
#: от переменной — значит требовать от неё быть функцией.
KERNEL_SEGMENT_SECTION = '## 5. '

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


def _is_family(token):
    """Имя-семейство: со звёздочкой (`block.*`) или с подстановкой (`providers.<имя>`)."""
    return bool(token) and ('*' in token or '<' in token)


def _is_name(token, allow_family=False):
    """Токен похож на имя сущности, а не на кусок прозы, шаблон или обрубок.

    Семейства (`block.*`, `kernel_create_*`, `[providers.<имя>].*`) по умолчанию не имена: иначе линтер
    начнёт сверять литералы с шаблоном и «находить» несуществующие сущности. Исключение — настройки:
    вердикт архитектора (ревизия захода 03) — секция-семейство СУЩЕСТВУЕТ, её надо показывать, поэтому
    там семейства принимаются и помечаются примечанием.
    """
    if not token or token.endswith('_'):
        return False
    if _is_family(token):
        return allow_family and bool(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.*<>а-яА-ЯёЁ]*', token))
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


def _table_names(text, allow_family=False):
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
            if _is_name(token, allow_family):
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
        # Пропущенное по правилам: не молчаливое выбрасывание, а видимый счёт с причиной —
        # иначе «в реестре нет имени» и «имя отфильтровано» выглядят одинаково.
        self.skipped = {'снесено': set(), 'метка': set(), 'семейное упоминание': set(), 'настройка ядра': set()}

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


#: Где ядро публикует переменные ядерного сегмента в коде: константы-имена менеджера глобальных (`PAUSE_NAME`,
#: `KERNEL_HASH_NAME`, `ENVIRONMENT_NAME`, …) — второй источник имён переменных рядом с `040` §5: канон вправе
#: упоминать переменную в любом разделе (`kernel_hash` — в 090), и это не делает её функцией.
KERNEL_SEGMENT_CODE = ('kernel/globals/manager.py', 'kernel/language.py')


def _kernel_segment_variables(root):
    """Имена переменных ядерного сегмента: из `040` §5 (до следующего раздела `## `) и из строковых констант имён в
    коде менеджера глобальных; у переменных постфиксов не бывает."""
    out = set()
    path = os.path.join(root, KERNEL_DOCS, 'architecture_040_kernel.md')
    if os.path.exists(path):
        text = _read(path)
        start = text.find(KERNEL_SEGMENT_SECTION)
        if start >= 0:
            end = text.find('\n## ', start + len(KERNEL_SEGMENT_SECTION))
            chunk = text[start:end if end > 0 else len(text)]
            out.update(t for t in _tokens(chunk) if t.startswith('kernel_') and _postfix(t) is None)
    for rel in KERNEL_SEGMENT_CODE:
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            continue
        for node in ast.walk(ast.parse(_read(path))):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str) and node.value.value.startswith('kernel_')
                    and _postfix(node.value.value) is None):
                out.add(node.value.value)
    return frozenset(out)


def _sentence_of(text, position):
    """Предложение вокруг позиции: маркер сноса ищется в нём, а не во всём документе.

    Границы — по точке, восклицательному, вопросительному знакам и переводу строки. Грубо, но ровно
    настолько, насколько нужно: «удалена» в соседнем абзаце к этому имени отношения не имеет.
    """
    left = max(text.rfind(ch, 0, position) for ch in '.!?\n')
    right = min((r for r in (text.find(ch, position) for ch in '.!?\n') if r >= 0), default=len(text))
    return text[left + 1:right].lower()


#: Файл настроек ядра: ключи словарей `*_SETTING_SPECS` — имена настроек; у имени настройки постфикса не бывает,
#: а префикс `kernel_` у неё — обычное дело (`kernel_language`, `kernel_integrity_check`).
KERNEL_SETTINGS_CODE = 'kernel/settings.py'


def _kernel_setting_names(root):
    """Имена настроек ядра: строковые ключи словарей `*_SETTING_SPECS` в `kernel/settings.py`."""
    out = set()
    path = os.path.join(root, KERNEL_SETTINGS_CODE)
    if not os.path.exists(path):
        return frozenset()
    for node in ast.walk(ast.parse(_read(path))):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict) and any(
                isinstance(target, ast.Name) and target.id.endswith('_SETTING_SPECS') for target in node.targets):
            out.update(key.value for key in node.value.keys
                       if isinstance(key, ast.Constant) and isinstance(key.value, str))
    return frozenset(out)


def _collect_kernel_names(glossary, root):
    """Функции, классы и переменные ядра: вид узнаётся по префиксу имени и по контексту упоминания.

    Короткое имя без постфикса — ещё не нарушение канона: это может быть переменная ядерного сегмента
    (у переменных постфиксов нет), упоминание снесённого, метка архитектора или семейное упоминание при
    существующей полной форме. Всё перечисленное отсеивается ДАННЫМИ, а не догадками по месту.
    """
    variables = _kernel_segment_variables(root)
    kernel_settings = _kernel_setting_names(root)
    short = []
    for path in _canon_docs(root):
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            text = _read(path)
            for token in _tokens(text):
                if token.startswith('kernel_') and '.' not in token:
                    if _postfix(token) is not None:
                        glossary.add('kernel_function', token, doc=rel)
                    elif token in SINGLE_LABELS:
                        glossary.skipped['метка'].add(token)
                    elif token in variables:
                        glossary.add('global_variable', token, doc=rel)
                    elif token in kernel_settings:
                        glossary.skipped['настройка ядра'].add(token)
                    elif any(marker in _sentence_of(text, text.find('`' + token + '`'))
                             for marker in REMOVAL_MARKERS):
                        glossary.skipped['снесено'].add(token)
                    else:
                        short.append((token, rel))
                elif re.fullmatch(r'Kernel[A-Za-z0-9_]+', token):
                    glossary.add('kernel_class', token, doc=rel)
                elif token.startswith(('before_kernel_', 'after_kernel_')):
                    glossary.add('event_derived', token, doc=rel)
    # Семейное упоминание — правило, утверждённое вердиктом архитектора (ревизия захода 04):
    # «короткая форма имени ядра, у которой в реестре есть полная форма с постфиксом, — семейное
    # упоминание, уступает полной». Разбирается ПОСЛЕ полного обхода: пока документы не прочитаны
    # целиком, полной формы можно ещё не знать.
    full = glossary.by_kind.get('kernel_function', {})
    for token, rel in short:
        if any(name.startswith(token + '_') and _postfix(name) for name in full):
            glossary.skipped['семейное упоминание'].add(token)
        else:
            glossary.add('kernel_function', token, doc=rel).note = 'без классового постфикса'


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
                allow_family = kind == 'setting'
                source = _table_names(chunk, allow_family) if table_only else _tokens(chunk)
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
                entry = glossary.add(kind, token, doc=rel)
                if kind == 'event_module':
                    # Вердикт архитектора (ревизия захода 03): §16 смешивает «модуль слушает» и
                    # «модуль приносит»; развести — правка регламента структуры арх-дока, не реестра.
                    entry.note = 'источник §16 (подписка или свой тип — не различается до правки регламента)'
                elif kind == 'setting' and _is_family(token):
                    entry.note = 'семейство'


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
    section16 = 0
    for name, kinds in sorted(seen.items()):
        if len(kinds) < 2:
            continue
        if 'event_module' in kinds and all(kind.startswith('event_') for kind in kinds):
            section16 += 1          # то же событие названо и у ядра, и в §16 модуля — см. примечание вида
            continue
        glossary.conflicts.append(f'`{name}` — одно имя в разных видах: {", ".join(sorted(kinds))}')
    if section16:
        glossary.conflicts.append(
            f'совпадений имён §16 арх-доков с событиями ядра: {section16} — ожидаемо, пока §16 не '
            f'разделён на «модуль слушает» и «модуль приносит» (правка регламента структуры арх-дока)')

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
    ('global_variable', 'Глобальные переменные ядерного сегмента',
     'объявлены в `040` §5.1; классового постфикса у переменной нет и быть не может'),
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
    lines += ['', '### Пропущено по правилам', '',
              'Не «потерялось», а отсеяно данными: упоминание снесённого (маркер в том же предложении), '
              'метка архитектора, семейное упоминание при существующей полной форме.', '']
    for reason, names in sorted(glossary.skipped.items()):
        shown = ', '.join(f'`{n}`' for n in sorted(names)) if names else '—'
        lines.append(f'- {reason}: {shown}')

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
