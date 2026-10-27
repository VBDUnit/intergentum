# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строгий профиль YAML ядра — текст лент: вызовы тулов, первое сообщение, права, роли, встроенные деревья
(приложение к ТЗ 1.10 §11; арх 044 §5а; ТЗ «полный YAML в ядре» §5, §8).

Профиль = прежнее поведение строгого YAML ядра (`kernel/lib/strict_yaml.py` до перевода на либу) + кавычки и flow при
чтении. Блочная структура — построчно, как прежде: отображения с отступами пробелами, блочные списки `- `, блок-литерал
`|` (`|-`, `|+`, индикатор отступа), комментарии `#`, разделитель документов `---` с нулевой колонки; пустые документы
опускаются, пустое значение — пустая строка. Скаляры — по `StrictSchema`: целое, дробное, `true`/`false` — только
в явной узкой форме, остальное — строки. Строка в кавычках (`'…'`, `"…"`) — всегда строка; flow `[a, b]` и `{a: b}` —
по тем же правилам (сканер и парсер либы, без якорей, ссылок и тегов). Якоря, ссылки, теги, свёрнутый блок `>`,
табуляция в отступе — ошибка разбора с позицией. Потолки — общие (`limits.py`).

Писатель — прежний байт в байт: кавычек и flow не пишет; то, что при чтении стало бы не строкой или не тем текстом,
пишет блок-литералом. Круг «записал → прочитал» цел (contract-тесты строгого YAML)."""

__all__ = ('StrictYamlError', 'loads', 'dumps', 'format_pair')

from kernel.lib.yaml import parser as ev
from kernel.lib.yaml.errors import YamlError, YamlLimitError
from kernel.lib.yaml.limits import MAX_DEPTH, check_input
from kernel.lib.yaml.parser import Parser
from kernel.lib.yaml.reader import Source
from kernel.lib.yaml.scanner import PLAIN, Scanner
from kernel.lib.yaml.schema import SCHEMAS

_SCHEMA = SCHEMAS['strict']
_INDENT_STEP = 2
_DOCUMENT_SEPARATOR = '---'
_SPECIAL_LEADING = frozenset('&*[{!"\'%@`|>')
#: Начало значения, которое разбирает сканер либы: кавычки и flow.
_FLOW_LEADING = frozenset('[{"\'')
_QUOTES = frozenset('"\'')

#: Хвост блок-литерала (YAML «chomping»): `|-` — без перевода строки, `|` — один, `|+` — все.
_STRIP, _CLIP, _KEEP = 'strip', 'clip', 'keep'


class StrictYamlError(YamlError):
    """Текст вне строгого профиля или неверная структура; `line` и `column` — с единицы."""

    def __init__(self, message, line, column=1):
        super().__init__(message, line, column, 'parse')


# --- чтение ---

class _Line:
    __slots__ = ('number', 'indent', 'text', 'column')

    def __init__(self, number, indent, text, column=None):
        self.number = number
        self.indent = indent
        self.text = text
        self.column = indent if column is None else column     # колонка начала `text` в исходной строке


def _scan(text):
    """Строки текста с отступом; комментарии и пустые строки выброшены (кроме содержимого блок-литералов —
    их читатель берёт из `raw`). Таб в строке — не ошибка сканера: внутри блок-литерала это содержимое; таб в отступе
    строки разметки ловит читатель (`_Reader.structural`)."""
    raw = text.split('\n')
    lines = []
    for number, line in enumerate(raw, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = len(line) - len(line.lstrip(' '))
        lines.append(_Line(number, indent, line[indent:].rstrip()))
    return raw, lines


def _strip_comment(value):
    """Комментарий после значения: ` #` до конца строки."""
    position = value.find(' #')
    if position >= 0:
        value = value[:position]
    return value.rstrip()


def _scalar(value, line, column):
    if not value:
        return ''
    head = value[0]
    if head in _SPECIAL_LEADING:
        raise StrictYamlError(f'значение начинается с «{head}»: якоря, ссылки, теги и свёрнутый блок «>» вне '
                              f'строгого профиля', line, column)
    return _SCHEMA.scalar(_SCHEMA.resolve(value), value)


def _is_item(text):
    return text.startswith('- ') or text == '-'


class _Mapping:
    __slots__ = ('indent', 'out')

    def __init__(self, indent):
        self.indent = indent
        self.out = {}


class _Sequence:
    __slots__ = ('indent', 'out')

    def __init__(self, indent):
        self.indent = indent
        self.out = []


class _Reader:
    """Построчный разбор документа без рекурсии: стек открытых отображений и списков (вложенность — до потолка
    `MAX_DEPTH`, как у полного YAML)."""

    def __init__(self, part, raw, lines):
        self.part = part
        self.raw = raw
        self.lines = lines
        self.position = 0
        self.offsets = None
        self.source = None

    def peek(self):
        return self.lines[self.position] if self.position < len(self.lines) else None

    @staticmethod
    def structural(line):
        """Строка разметки (ключ, элемент списка) не начинается с таба: отступы — только пробелами."""
        if line.text.startswith('\t'):
            raise StrictYamlError('табуляция запрещена: отступы — пробелами', line.number, line.indent + 1)
        return line

    def take(self):
        line = self.lines[self.position]
        self.position += 1
        return line

    def open(self, indent):
        """Узел на отступе `indent`: отображение или список — по первой строке."""
        line = self.structural(self.peek())
        return _Sequence(indent) if _is_item(line.text) else _Mapping(indent)

    def document(self):
        root = self.open(0)
        stack = [root]
        while stack:
            frame = stack[-1]
            child = self.mapping_step(frame) if isinstance(frame, _Mapping) else self.sequence_step(frame)
            if child is False:
                stack.pop()
            elif child is not None:
                if len(stack) >= MAX_DEPTH:
                    line = self.peek()
                    raise YamlLimitError(f'вложенность глубже {MAX_DEPTH} уровней', line.number, line.indent + 1)
                stack.append(child)
        return root.out

    def mapping_step(self, frame):
        """Одна пара отображения; `False` — отображение кончилось; узел — вложенный блок (открыт)."""
        indent, out = frame.indent, frame.out
        line = self.peek()
        if line is None or line.indent < indent:
            return False
        self.structural(line)
        if line.indent > indent:
            raise StrictYamlError('лишний отступ: строка не принадлежит ни одному ключу', line.number, line.indent + 1)
        if _is_item(line.text):
            raise StrictYamlError('элемент списка на уровне отображения', line.number, indent + 1)
        key, value, column = self.split_key(line)
        if key in out:
            raise StrictYamlError(f'ключ «{key}» повторяется', line.number, indent + 1)
        self.take()
        if value.startswith('|'):
            out[key] = self.literal(line, indent, *_literal_header(value, line))
        elif value and value[0] in _FLOW_LEADING:
            out[key] = self.flow(line, column)
        elif value:
            out[key] = _scalar(_strip_comment(value), line.number, line.indent + len(line.text) - len(value) + 1)
        else:
            following = self.peek()
            if following is not None and following.indent > indent:
                child = self.open(following.indent)
                out[key] = child.out
                return child
            out[key] = ''
        return None

    def split_key(self, line):
        """`(ключ, значение, колонка значения в исходной строке)`; ключ в кавычках — строка как есть."""
        text = line.text
        if text[0] in _QUOTES:
            key, end = self.quoted_key(line)
            rest = text[end - line.column:]
            if not (rest == ':' or rest.startswith(': ')):
                raise StrictYamlError('ожидалась пара «ключ: значение»', line.number, line.indent + 1)
            value = rest[2:]
            column = end + 2 + len(value) - len(value.lstrip())
            return key, value.strip(), column
        if text.endswith(':'):
            key, value = text[:-1], ''
            position = len(text) - 1
        else:
            position = text.find(': ')
            if position < 0:
                raise StrictYamlError('ожидалась пара «ключ: значение»', line.number, line.indent + 1)
            key, value = text[:position], text[position + 2:]
        key = key.strip()
        if not key:
            raise StrictYamlError('пустой ключ', line.number, line.indent + 1)
        if key[0] in _SPECIAL_LEADING or key[0] == '-':
            raise StrictYamlError(f'ключ начинается с «{key[0]}»', line.number, line.indent + 1)
        column = line.column + position + 2 + len(value) - len(value.lstrip())
        return key, value.strip(), column

    def sequence_step(self, frame):
        indent, out = frame.indent, frame.out
        line = self.peek()
        if line is None or line.indent < indent:
            return False
        self.structural(line)
        if line.indent > indent:
            raise StrictYamlError('лишний отступ в списке', line.number, line.indent + 1)
        if not _is_item(line.text):
            raise StrictYamlError('ожидался элемент списка «- »', line.number, indent + 1)
        self.take()
        rest = line.text[2:].strip() if line.text != '-' else ''
        column = line.column + 2 + (len(line.text[2:]) - len(line.text[2:].lstrip())) if rest else 0
        if not rest:
            following = self.peek()
            if following is not None and following.indent > indent:
                child = self.open(following.indent)
                out.append(child.out)
                return child
            out.append('')
            return None
        if rest.startswith('|'):
            out.append(self.literal(line, indent, *_literal_header(rest, line)))
            return None
        if rest[0] in _QUOTES and self.quoted_pair(line, column):
            return self.item_mapping(line, indent, rest, column, out)
        if rest[0] in _FLOW_LEADING:
            out.append(self.flow(line, column))
            return None
        if self.looks_like_pair(rest):
            return self.item_mapping(line, indent, rest, column, out)
        out.append(_scalar(_strip_comment(rest), line.number, indent + 3))
        return None

    def item_mapping(self, line, indent, rest, column, out):
        """Отображение внутри элемента: первая пара — на строке элемента, остальные — на отступе элемента + 2."""
        item_indent = indent + 2
        self.lines.insert(self.position, _Line(line.number, item_indent, rest, column))
        child = _Mapping(item_indent)
        out.append(child.out)
        return child

    @staticmethod
    def looks_like_pair(text):
        if text.endswith(':'):
            return True
        position = text.find(': ')
        return position > 0 and text[0] not in _SPECIAL_LEADING

    def literal(self, line, indent, chomp, step):
        """Блок-литерал: строки исходного текста с отступом больше `indent`, до первой не такой. Отступ содержимого —
        `indent + step` по индикатору (`|2`), без него — по первой непустой строке; строка из одних пробелов длиннее
        отступа — содержимое. Хвост: `-` — без перевода строки, по умолчанию — один, `+` — все, как написаны."""
        start = line.number                      # номер строки с «|» (с единицы)
        content = []
        number = start
        content_indent = indent + step if step else None
        while number < len(self.raw):
            raw = self.raw[number]
            if raw.strip() == '':
                keep = content_indent is not None and len(raw) > content_indent
                content.append(raw[content_indent:] if keep else '')
                number += 1
                continue
            current = len(raw) - len(raw.lstrip(' '))
            if content_indent is None:
                if current <= indent:
                    break
                content_indent = current
            if current < content_indent:
                break
            content.append(raw[content_indent:])
            number += 1
        lines = len(content)
        while content and content[-1] == '':
            content.pop()
        # Сдвинуть позицию читателя за строки, вошедшие в литерал.
        self.skip_through(start + lines)
        if chomp == _KEEP:
            return '\n'.join(content + [''] * (lines - len(content))) + ('\n' if lines else '')
        text = '\n'.join(content)
        return text + '\n' if chomp == _CLIP and content else text

    def skip_through(self, last):
        while self.position < len(self.lines) and self.lines[self.position].number <= last:
            self.position += 1

    # --- кавычки и flow: сканер и парсер либы ---

    def offset(self, number, column):
        if self.offsets is None:
            self.offsets = [0]
            for raw in self.raw:
                self.offsets.append(self.offsets[-1] + len(raw) + 1)
        return self.offsets[number - 1] + column

    def scanner(self, number, column):
        if self.source is None:
            self.source = Source(self.part)
        scanner = Scanner(self.part, self.source)
        scanner.tokens = []                      # без начала потока: читается один узел с места
        scanner.position = self.offset(number, column)
        scanner.line = number - 1
        scanner.line_begin = self.offsets[number - 1]
        scanner.allow_simple_key = False         # узел — не неявный ключ: за ним сканер не заглядывает
        scanner.line_has_token = True
        return scanner

    def quoted_key(self, line):
        """Ключ в кавычках с начала строки разметки → `(строка, колонка за закрывающей кавычкой)`."""
        scanner = self.scanner(line.number, line.column)
        try:
            token = scanner.take()
        except YamlError as error:
            raise StrictYamlError(error.reason, error.line, error.column) from None
        return token.value, token.end - self.offsets[line.number - 1]

    def quoted_pair(self, line, column):
        """`- "ключ": значение` — пара (а не строка в кавычках)?"""
        scanner = self.scanner(line.number, column)
        try:
            token = scanner.take()
        except YamlError as error:
            raise StrictYamlError(error.reason, error.line, error.column) from None
        if self.source.locate(token.end)[0] != line.number:
            return False
        tail = self.part[token.end:self.source.line_end(token.end)]
        return tail == ':' or tail.startswith(': ')

    def flow(self, line, column):
        """Значение в кавычках или flow-коллекция с колонки `column` строки `line` (может занять несколько строк);
        за ним до конца строки — только пробелы и комментарий."""
        scanner = self.scanner(line.number, column)
        parser = Parser(scanner, allow_properties=False)
        parser.state = parser._flow_node
        parser.depth = 0
        try:
            value, end = self.build(parser.events())
        except YamlError as error:
            if isinstance(error, (StrictYamlError, YamlLimitError)):
                raise
            raise StrictYamlError(error.reason, error.line, error.column) from None
        last, _ = self.source.locate(end)
        tail = self.part[end:self.source.line_end(end)]
        stripped = tail.lstrip(' \t')
        if stripped and not (stripped.startswith('#') and len(stripped) < len(tail)):
            column = self.source.locate(end)[1] + len(tail) - len(stripped)
            raise StrictYamlError('лишний текст после значения', last, column)
        self.skip_through(last)
        return value

    def build(self, events):
        """События одного flow-узла → значение по `StrictSchema`; повтор ключа — ошибка; ключ — строка или скаляр."""
        stack = []
        result = None
        end = 0
        for event in events:
            kind = event.kind
            if kind in (ev.SEQUENCE_START, ev.MAPPING_START):
                stack.append([[] if kind == ev.SEQUENCE_START else {}, None, False])
                continue
            if kind in (ev.SEQUENCE_END, ev.MAPPING_END):
                value = stack.pop()[0]
                end = event.end
            else:
                if event.style == PLAIN:
                    value = _SCHEMA.scalar(_SCHEMA.resolve(event.value), event.value) if event.value else ''
                else:
                    value = event.value
                end = event.end
            if not stack:
                result = value
                continue
            top = stack[-1]
            if isinstance(top[0], list):
                top[0].append(value)
            elif not top[2]:
                if isinstance(value, (list, dict)):
                    line, column = self.source.locate(event.start)
                    raise StrictYamlError('ключ — коллекция: в строгом профиле ключи — скаляры', line, column)
                if value in top[0]:
                    line, column = self.source.locate(event.start)
                    raise StrictYamlError(f'ключ «{value}» повторяется', line, column)
                top[1], top[2] = value, True
            else:
                top[0][top[1]] = value
                top[2] = False
        return result, end


def _literal_header(value, line):
    """Заголовок блок-литерала `|` + необязательные индикатор отступа (цифра 1–9) и хвоста (`-`, `+`) в любом
    порядке → `(хвост, шаг отступа или 0)`; комментарий после — допустим."""
    body = _strip_comment(value)[1:]
    chomp, step = _CLIP, 0
    for ch in body:
        if ch in '-+' and chomp == _CLIP:
            chomp = _STRIP if ch == '-' else _KEEP
        elif ch in '123456789' and not step:
            step = int(ch)
        else:
            raise StrictYamlError(f'заголовок блок-литерала «{value}»: после «|» — только цифра отступа и «-» или «+»',
                                  line.number, line.indent + 1)
    return chomp, step


def loads(text):
    """Разобрать текст в список документов (пустые документы — только комментарии — опускаются)."""
    if not isinstance(text, str):
        raise TypeError('strict_yaml.loads ждёт строку')
    check_input(text)
    documents = []
    chunk = []
    parts = []
    source = text[:-1] if text.endswith('\n') else text    # за последним переводом строки строки нет
    for line in source.split('\n'):
        if line.rstrip() == _DOCUMENT_SEPARATOR:            # разделитель — с нулевой колонки, как в YAML
            parts.append('\n'.join(chunk))
            chunk = []
        else:
            chunk.append(line)
    parts.append('\n'.join(chunk))
    offset = 0
    for part in parts:
        raw, lines = _scan(part)
        if lines:
            reader = _Reader(part, raw, lines)
            first = lines[0]
            if first.indent != 0:
                raise StrictYamlError('документ начинается с отступа', first.number + offset, first.indent + 1)
            try:
                document = reader.document()
                rest = reader.peek()
            except YamlLimitError as error:
                raise YamlLimitError(error.reason, error.line + offset, error.column) from None
            except StrictYamlError as error:
                raise StrictYamlError(error.reason, error.line + offset, error.column) from None
            if rest is not None:
                raise StrictYamlError('лишний текст после документа', rest.number + offset, rest.indent + 1)
            documents.append(document)
        offset += len(raw) + 1
    return documents


# --- запись ---

def _needs_literal(text, typed):
    if text == '' or '\n' in text or text != text.strip() or ' #' in text:
        return True
    if text[0] in _SPECIAL_LEADING or text[0] in '-#' or text.endswith(':') or ': ' in text:
        return True
    # В типизированном тексте (деревья) строка, похожая на число или булево, пишется литералом, иначе читатель
    # вернёт число; в нетипизированном (аргументы тулов — по схеме всегда текст) — как есть.
    return typed and (_scalar(text, 0, 0) != text or text in ('true', 'false'))


def _literal(text, indent):
    """Блок-литерал без потерь: хвост — `|-` (без перевода строки), `|` (один), `|+` (больше одного); индикатор
    отступа (`|2`) — когда первую строку содержимого начинают пробелы или есть строка из одних пробелов, иначе общий
    отступ значения читатель принял бы за отступ блока."""
    pad = ' ' * indent
    if not text.endswith('\n'):
        chomp, body = '-', text
    elif text.endswith('\n\n') or text == '\n':
        chomp, body = '+', text[:-1]
    else:
        chomp, body = '', text[:-1]
    lines = body.split('\n')
    first = next((line for line in lines if line), '')
    marked = first[:1].isspace() or any(line and not line.strip() for line in lines)
    head = '|' + (str(_INDENT_STEP) if marked else '') + chomp
    out = [head]
    for line in lines:
        out.append(pad + line if line else '')
    return '\n'.join(out)


def _scalar_text(value, indent, typed=True):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        if 'e' in text or 'inf' in text or 'nan' in text:
            raise TypeError(f'дробное {value!r} не выражается в подмножестве YAML')
        return text
    if isinstance(value, str):
        return _literal(value, indent) if _needs_literal(value, typed) else value
    raise TypeError(f'значение {value!r} ({type(value).__name__}) не выражается в подмножестве YAML')


def _key_text(key):
    if not isinstance(key, str) or not key or key != key.strip() or ':' in key or '#' in key or '\n' in key \
            or key[0] in _SPECIAL_LEADING or key[0] == '-':
        raise TypeError(f'ключ {key!r} не выражается в подмножестве YAML')
    return key


def _emit(value, indent, lines, typed=True):
    pad = ' ' * indent
    if isinstance(value, dict):
        for key, item in value.items():
            _emit_pair(_key_text(key), item, indent, lines, typed)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                if not item:
                    raise TypeError('пустое отображение в списке не выражается в подмножестве YAML')
                sub = []
                _emit(item, indent + _INDENT_STEP, sub, typed)
                first = sub[0][indent + _INDENT_STEP:]
                lines.append(f'{pad}- {first}')
                lines.extend(sub[1:])
            elif isinstance(item, (list, tuple)):
                raise TypeError('список списков не выражается в подмножестве YAML')
            else:
                lines.append(f'{pad}- {_scalar_text(item, indent + _INDENT_STEP, typed)}')
        return
    raise TypeError(f'узел {type(value).__name__} не выражается в подмножестве YAML')


def _emit_pair(key, item, indent, lines, typed=True):
    pad = ' ' * indent
    if isinstance(item, dict):
        if not item:
            raise TypeError(f'пустое отображение под ключом {key!r} не выражается в подмножестве YAML')
        lines.append(f'{pad}{key}:')
        _emit(item, indent + _INDENT_STEP, lines, typed)
    elif isinstance(item, (list, tuple)):
        if not item:
            raise TypeError(f'пустой список под ключом {key!r} не выражается в подмножестве YAML')
        lines.append(f'{pad}{key}:')
        _emit(item, indent + _INDENT_STEP, lines, typed)
    else:
        lines.append(f'{pad}{key}: {_scalar_text(item, indent + _INDENT_STEP, typed)}')


def format_pair(key, value, *, typed=True):
    """Одна пара «ключ: значение» верхнего уровня (без завершающего перевода строки) — для сборки текста по частям.
    `typed=False` — строки, похожие на числа, пишутся как есть (текст аргументов тулов, вид известен по схеме)."""
    lines = []
    _emit_pair(_key_text(key), value, 0, lines, typed)
    return '\n'.join(lines)


def dumps(value, *, documents=False, typed=True):
    """Структура → текст подмножества (с завершающим переводом строки); `documents=True` — список документов
    через `---`; `typed=False` — см. `format_pair`."""
    if documents:
        return '---\n'.join(dumps(item, typed=typed) for item in value)
    lines = []
    _emit(value, 0, lines, typed)
    return '\n'.join(lines) + '\n'
