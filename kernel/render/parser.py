# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор шаблона в неизменяемое дерево узлов (арх 040 §6.4; ТЗ 1.12 §2.2 п.2; записка §3).

Два прохода. Сканер режет текст на лексемы: текст, литералы `{{{` и `}}}`, тег `{{…}}` (содержимое непрозрачно),
сырой блок, тег `{{#iif}}` с телом дерева, одиночные `{`, `}`, `|`. Затем сопоставление скобок вариативности —
стеком, в пределах одного блока (теги открытия, `else`, `{{#or}}` и закрытия — границы: скобка внутри `{{#if}}`
не находит пару снаружи), и для каждой `{` — есть ли у неё `|` на своём уровне. Парсер идёт по лексемам
рекурсивным спуском: группа с парой и своей `|` — вариативность, с парой без `|` — текст в скобках, без пары —
просто текст. Ни одного возврата назад: разбор линеен по длине шаблона.
"""
import dataclasses
import re

from kernel.render.errors import RenderAssertionError, TemplateSyntaxError

#: Предел вложенности блоков и групп. Физика: та же глубина, что у деревьев утверждений 042 (256); глубже —
#: ошибка синтаксиса, а не переполнение стека интерпретатора на чужом шаблоне.
MAX_DEPTH = 256
#: Ближайший спецсимвол сканера — статичный шаблон из кода.
_SPECIAL = re.compile(r'[{}|]')
_TAG_KEYWORD = re.compile(r'\s*#iif(?=[\s}])')
_TAG_LINE = re.compile(r'^\s*#@tag\s+(\S+)\s*$', re.MULTILINE)
_WEIGHT = re.compile(r'\s*(\d+(?:\.\d+)?)::')
_OPENERS = ('if', 'each', 'lod')

MISSING = object()


# --- узлы ---

@dataclasses.dataclass(frozen=True, slots=True)
class Path:
    kind: str                     # data / this / index / key / global / now / root
    up: int
    segments: tuple
    text: str


@dataclasses.dataclass(frozen=True, slots=True)
class Text:
    text: str
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class Var:
    path: Path
    default: object               # текст дефолта или MISSING
    raw: str
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class If:
    path: Path
    body: tuple
    otherwise: tuple
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class Each:
    path: Path
    body: tuple
    otherwise: tuple
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class Iif:
    path: Path
    tree: object
    tag: object
    body: tuple
    otherwise: tuple
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class Lod:
    branches: tuple               # отсортированы по токенам сырого текста, от короткой к жирной
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class Variants:
    options: tuple                # ((вес, узлы), …)
    offset: int


@dataclasses.dataclass(frozen=True, slots=True)
class TextTemplate:
    """Разобранный шаблон — явный объект вызывающего (ТЗ 1.12 §2.2 п.10): один разбор на много рендеров.
    Флаги миров и порядок веток `{{#lod}}` зафиксированы на момент разбора."""

    source: str
    nodes: tuple
    substitute_jinja: bool
    substitute_variants: bool
    global_paths: tuple           # ((имя переменной, текст пути), …)
    now_paths: tuple              # тексты путей `now.*`
    has_iif: bool

    def position(self, offset):
        """`(строка, столбец)` с единицы для смещения в исходнике."""
        line = self.source.count('\n', 0, offset) + 1
        return line, offset - (self.source.rfind('\n', 0, offset) + 1) + 1


def _position(source, offset):
    line = source.count('\n', 0, offset) + 1
    return line, offset - (source.rfind('\n', 0, offset) + 1) + 1


def _syntax(source, offset, message):
    line, column = _position(source, offset)
    return TemplateSyntaxError(message, line, column)


# --- сканер ---

@dataclasses.dataclass(slots=True)
class _Token:
    kind: str                     # text / tag / raw / iif / lb / rb / pipe
    value: object
    offset: int
    end: int
    match: int = -1               # у lb — индекс парной rb
    has_pipe: bool = False        # у lb — есть ли своя | на верхнем уровне
    owner: int = -1               # у pipe — индекс lb-хозяина


def _skip_toml_string(source, i):
    """Индекс за концом строки TOML, начинающейся в `i` (базовая, литеральная, многострочные)."""
    for quote in ('"""', "'''"):
        if source.startswith(quote, i):
            end = source.find(quote, i + 3)
            return -1 if end < 0 else end + 3
    quote = source[i]
    j = i + 1
    while j < len(source):
        char = source[j]
        if char == '\\' and quote == '"':
            j += 2
            continue
        if char == quote:
            return j + 1
        if char == '\n':
            return -1
        j += 1
    return -1


def _scan_iif(source, start, head_end):
    """Тег `{{#iif …}}` с `start` (на `{{`): `(ключ, тело дерева, конец тега)`; конец тела — `}}` нулевого
    уровня одиночных скобок вне строк и комментариев TOML."""
    newline = source.find('\n', head_end)
    close = source.find('}}', head_end)
    if close < 0:
        raise _syntax(source, start, 'тег {{#iif}} не закрыт')
    if newline < 0 or close < newline:
        return source[head_end:close].strip(), '', close + 2
    key = source[head_end:newline].strip()
    i = newline + 1
    depth = 0
    while i < len(source):
        char = source[i]
        if char == '#':
            end = source.find('\n', i)
            i = len(source) if end < 0 else end
            continue
        if char in '"\'':
            end = _skip_toml_string(source, i)
            if end < 0:
                raise _syntax(source, i, 'строка TOML в дереве {{#iif}} не закрыта')
            i = end
            continue
        if char == '{':
            depth += 1
        elif char == '}':
            if depth == 0 and source.startswith('}}', i):
                return key, source[newline + 1:i], i + 2
            if depth == 0:
                # Лишняя `}` — ошибка в её месте (ТЗ 1.15ж, пакет 4.14: R-04), а не прощение счётчиком: иначе она
                # доезжала до разбора TOML на рендере и ошибка указывала на начало тега.
                raise _syntax(source, i, 'лишняя «}» в дереве {{#iif}}')
            depth -= 1
        i += 1
    raise _syntax(source, start, 'тег {{#iif}} не закрыт')


def _scan(source, jinja, variants):
    tokens = []
    text_start = None

    def flush(upto):
        nonlocal text_start
        if text_start is not None and upto > text_start:
            tokens.append(_Token('text', source[text_start:upto], text_start, upto))
        text_start = None

    i, n = 0, len(source)
    while i < n:
        if source.startswith('{{{', i):
            flush(i)
            tokens.append(_Token('text', '{', i, i + 3))
            i += 3
            continue
        if source.startswith('}}}', i):
            flush(i)
            tokens.append(_Token('text', '}', i, i + 3))
            i += 3
            continue
        if jinja and source.startswith('{{', i):
            flush(i)
            keyword = _TAG_KEYWORD.match(source, i + 2)
            if keyword:
                key, body, end = _scan_iif(source, i, keyword.end())
                tokens.append(_Token('iif', (key, body), i, end))
                i = end
                continue
            close = source.find('}}', i + 2)
            if close < 0:
                raise _syntax(source, i, 'тег {{…}} не закрыт')
            content = source[i + 2:close]
            if content.strip() == '#raw':
                stop = source.find('{{/raw}}', close + 2)
                if stop < 0:
                    raise _syntax(source, i, 'сырой блок {{#raw}} не закрыт')
                tokens.append(_Token('raw', source[close + 2:stop], i, stop + 8))
                i = stop + 8
                continue
            tokens.append(_Token('tag', content, i, close + 2))
            i = close + 2
            continue
        char = source[i]
        if variants and char in '{}|':
            flush(i)
            tokens.append(_Token({'{': 'lb', '}': 'rb', '|': 'pipe'}[char], char, i, i + 1))
            i += 1
            continue
        if text_start is None:
            text_start = i
        found = _SPECIAL.search(source, i + 1)
        i = found.start() if found else n
    flush(n)
    _match_braces(tokens)
    return tokens


def _tag_role(content):
    word = content.strip().split(None, 1)
    head = word[0] if word else ''
    if head.startswith('#') and head[1:] in _OPENERS:
        return 'open'
    if head.startswith('/'):
        return 'close'
    if head in ('else', '#or'):
        return 'boundary'
    return None


def _match_braces(tokens):
    """Пары `{`–`}` и хозяева `|` — стеком, в пределах блока (границы блоков стек не пересекает)."""
    scopes = [[]]
    for index, token in enumerate(tokens):
        if token.kind in ('tag', 'iif'):
            role = 'open' if token.kind == 'iif' else _tag_role(token.value)
            if role == 'open':
                scopes.append([])
            elif role == 'close':
                if len(scopes) > 1:
                    scopes.pop()
                else:
                    scopes[-1] = []
            elif role == 'boundary':
                scopes[-1] = []
        elif token.kind == 'lb':
            scopes[-1].append(index)
        elif token.kind == 'rb':
            if scopes[-1]:
                tokens[scopes[-1].pop()].match = index
        elif token.kind == 'pipe':
            if scopes[-1]:
                owner = scopes[-1][-1]
                token.owner = owner
                tokens[owner].has_pipe = True


# --- парсер ---

class _Parser:
    def __init__(self, source, tokens, estimate, parse_tree):
        self.source = source
        self.tokens = tokens
        self.estimate = estimate
        self.parse_tree = parse_tree
        self.globals = []
        self.nows = []
        self.has_iif = False

    def error(self, offset, message):
        return _syntax(self.source, offset, message)

    def path(self, text, offset, allow_root=False):
        raw = text.strip()
        if not raw:
            if allow_root:
                return Path('root', 0, (), '')
            raise self.error(offset, 'пустой путь в теге')
        rest, up = raw, 0
        while rest.startswith('../'):
            rest, up = rest[3:], up + 1
        if not rest or any(char.isspace() or char in '{}|' for char in rest):
            raise self.error(offset, f'неверный путь {raw!r}')
        if rest in ('@index', '@key'):
            if up:
                raise self.error(offset, f'неверный путь {raw!r}: {rest} — только текущего уровня')
            return Path(rest[1:], 0, (), raw)
        segments = tuple(rest.split('.'))
        if any(not segment for segment in segments):
            raise self.error(offset, f'неверный путь {raw!r}: пустой компонент')
        head = segments[0]
        if head == 'this':
            return Path('this', up, segments[1:], raw)
        if up == 0 and head.casefold() in ('global', 'now'):
            if len(segments) < 2:
                raise self.error(offset, f'неверный путь {raw!r}: после «{head}.» нужно имя')
            kind = head.casefold()
            if kind == 'global':
                self.globals.append((segments[1], raw))
            else:
                self.nows.append(raw)
            return Path(kind, 0, segments[1:], raw)
        return Path('data', up, segments, raw)

    def parse(self):
        nodes, index, stop = self.sequence(0, len(self.tokens), (), 0, -1)
        if stop is not None:
            token = self.tokens[index]
            raise self.error(token.offset, f'неожиданный тег {{{{{token.value.strip()}}}}}')
        return nodes

    def sequence(self, index, end, stops, depth, group):
        """Узлы до `end` или до тега из `stops` (или `|` своей группы): `(узлы, индекс, найденная остановка)`."""
        if depth > MAX_DEPTH:
            token = self.tokens[min(index, len(self.tokens) - 1)]
            raise self.error(token.offset, f'вложенность глубже {MAX_DEPTH}')
        nodes = []
        while index < end:
            token = self.tokens[index]
            kind = token.kind
            if kind == 'text':
                nodes.append(Text(token.value, token.offset))
                index += 1
            elif kind == 'raw':
                nodes.append(Text(token.value, token.offset))
                index += 1
            elif kind == 'pipe':
                if group >= 0 and token.owner == group:
                    return tuple(nodes), index, '|'
                nodes.append(Text('|', token.offset))
                index += 1
            elif kind == 'rb':
                nodes.append(Text('}', token.offset))
                index += 1
            elif kind == 'lb':
                index = self.group(token, index, nodes, depth)
            elif kind == 'iif':
                node, index = self.iif(token, index, depth)
                nodes.append(node)
            else:
                content = token.value.strip()
                head = content.split(None, 1)[0] if content else ''
                if head in stops:
                    return tuple(nodes), index, head
                if head.startswith('/') or head in ('else', '#or'):
                    raise self.error(token.offset, f'неожиданный тег {{{{{content}}}}}')
                if head.startswith('#'):
                    node, index = self.block(token, index, depth)
                    nodes.append(node)
                else:
                    nodes.append(self.var(token))
                    index += 1
        return tuple(nodes), index, None

    def var(self, token):
        content = token.value
        if '|' in content:
            path_text, default = content.split('|', 1)
        else:
            path_text, default = content, MISSING
        return Var(self.path(path_text, token.offset), default, self.source[token.offset:token.end], token.offset)

    def group(self, token, index, nodes, depth):
        if token.match < 0:
            nodes.append(Text('{', token.offset))
            return index + 1
        if not token.has_pipe:
            inner, _, _ = self.sequence(index + 1, token.match, (), depth + 1, -1)
            nodes.append(Text('{', token.offset))
            nodes.extend(inner)
            nodes.append(Text('}', self.tokens[token.match].offset))
            return token.match + 1
        options = []
        cursor = index + 1
        while True:
            weight, cursor = self.weight(cursor, token.match)
            inner, cursor, stop = self.sequence(cursor, token.match, (), depth + 1, index)
            options.append((weight, inner))
            if stop != '|':
                break
            cursor += 1
        nodes.append(Variants(tuple(options), token.offset))
        return token.match + 1

    def weight(self, cursor, end):
        """Префикс веса `N::` у варианта; без префикса — 1. Сам префикс из текста удаляется."""
        if cursor < end and self.tokens[cursor].kind == 'text':
            token = self.tokens[cursor]
            found = _WEIGHT.match(token.value)
            if found:
                rest = token.value[found.end():]
                if rest:
                    self.tokens[cursor] = _Token('text', rest, token.offset + found.end(), token.end)
                    return float(found.group(1)), cursor
                return float(found.group(1)), cursor + 1
        return 1.0, cursor

    def block(self, token, index, depth):
        content = token.value.strip()
        head, _, argument = content.partition(' ')
        name = head[1:]
        if name == 'lod':
            if argument.strip():
                raise self.error(token.offset, '{{#lod}} без аргументов')
            return self.lod(token, index, depth)
        if name not in ('if', 'each'):
            raise self.error(token.offset, f'неизвестный блок {{{{{content}}}}}')
        if not argument.strip():
            raise self.error(token.offset, f'у блока {{{{#{name}}}}} нет пути')
        path = self.path(argument, token.offset)
        closer = '/' + name
        body, index, stop = self.sequence(index + 1, len(self.tokens), ('else', closer), depth + 1, -1)
        otherwise = ()
        if stop == 'else':
            otherwise, index, stop = self.sequence(index + 1, len(self.tokens), (closer,), depth + 1, -1)
        if stop != closer:
            raise self.error(token.offset, f'блок {{{{#{name}}}}} не закрыт')
        cls = If if name == 'if' else Each
        return cls(path, body, otherwise, token.offset), index + 1

    def iif(self, token, index, depth):
        key, body_text = token.value
        if not body_text.strip():
            raise self.error(token.offset, 'у {{#iif}} нет дерева утверждений')
        path = self.path(key, token.offset, allow_root=True)
        found = _TAG_LINE.search(body_text)
        tag = found.group(1) if found else None
        if self.parse_tree is None:
            raise self.error(token.offset, '{{#iif}}: движка деревьев утверждений нет')
        tree = self.parse_tree(body_text, *_position(self.source, token.offset))
        self.has_iif = True
        body, index, stop = self.sequence(index + 1, len(self.tokens), ('else', '/iif'), depth + 1, -1)
        otherwise = ()
        if stop == 'else':
            otherwise, index, stop = self.sequence(index + 1, len(self.tokens), ('/iif',), depth + 1, -1)
        if stop != '/iif':
            raise self.error(token.offset, 'блок {{#iif}} не закрыт')
        return Iif(path, tree, tag, body, otherwise, token.offset), index + 1

    def lod(self, token, index, depth):
        branches = []
        start = token.end
        while True:
            nodes, index, stop = self.sequence(index + 1, len(self.tokens), ('#or', '/lod'), depth + 1, -1)
            if stop is None:
                raise self.error(token.offset, 'блок {{#lod}} не закрыт')
            stop_token = self.tokens[index]
            branches.append((self.estimate(self.source[start:stop_token.offset]), len(branches), nodes))
            start = stop_token.end
            if stop == '/lod':
                break
        branches.sort(key=lambda item: (item[0], item[1]))                # устойчиво: равные — в авторском порядке
        return Lod(tuple(nodes for _, _, nodes in branches), token.offset), index + 1


def parse_template(source, *, jinja, variants, estimate, parse_tree):
    """`TextTemplate` из текста; `estimate(текст) → число токенов`, `parse_tree(тело, строка, столбец) → дерево`."""
    if not isinstance(source, str):
        raise TypeError(f'шаблон — строка, получено {type(source).__name__}')
    parser = _Parser(source, _scan(source, jinja, variants), estimate, parse_tree)
    nodes = parser.parse()
    return TextTemplate(source, nodes, jinja, variants, tuple(parser.globals), tuple(parser.nows), parser.has_iif)


def data_names(template, *, level=None):
    """Имена мира данных, которые шаблон спросит у вызывающего (ТЗ 2.5, К-3): пути `{{…}}` верхнего уровня — в
    подстановках, условиях (`if`, `iif`) и их ветках, у `each` — только сам перебираемый путь; тело `each`
    относительно элемента и вызывающему не принадлежит; `this`, `@index`, `@key`, `../`, `global.*`, `now.*` — не
    данные вызывающего. Порядок — по месту в тексте, без повторов."""
    from kernel.render import lod
    found = []

    def walk(nodes, top):
        for node in nodes:
            if isinstance(node, (Var, If, Each, Iif)) and top and node.path.kind == 'data' and node.path.up == 0:
                found.append((node.offset, node.path.text))
            if isinstance(node, (If, Iif)):
                walk(node.body, top)
                walk(node.otherwise, top)
            elif isinstance(node, Each):
                walk(node.body, False)
                walk(node.otherwise, top)
            elif isinstance(node, Lod):
                if level is None:
                    for branch in node.branches:
                        walk(branch, top)
                else:
                    walk(node.branches[lod.index(level, len(node.branches))], top)
            elif isinstance(node, Variants):
                for _weight, option in node.options:
                    walk(option, top)

    walk(template.nodes, True)
    return tuple(dict.fromkeys(name for _offset, name in sorted(found)))


def lod_branch_counts(template):
    """Число веток каждого блока `{{#lod}}` шаблона — и вложенного — по месту в тексте (решение 23.10, В2): подбору
    детализации нужен шаг спуска уровня = 1 / наибольшее число веток. Блоков нет — пустой кортеж."""
    found = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, (If, Each, Iif)):
                walk(node.body)
                walk(node.otherwise)
            elif isinstance(node, Lod):
                found.append((node.offset, len(node.branches)))
                for branch in node.branches:
                    walk(branch)
            elif isinstance(node, Variants):
                for _weight, option in node.options:
                    walk(option)

    walk(template.nodes)
    return tuple(count for _offset, count in sorted(found))


def tree_parse_error(error, line, column):
    """Ошибка разбора дерева `{{#iif}}` (превышение лимитов и т.п.) — ошибкой рендера с местом тега."""
    return RenderAssertionError(f'дерево {{{{#iif}}}} не загружается: {error}', line, column)
