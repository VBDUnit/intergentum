# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строгое подмножество YAML — текст лент: вызовы тулов, первое сообщение, встроенные деревья (приложение к
ТЗ 1.10 §11; арх 044 §5а: единственный источник правды о формате вызова живёт в ядре).

Подмножество (и ничего сверх): отображения с отступами пробелами, вложенные отображения, блочные списки `- `,
блок-литерал `|` (с одним завершающим переводом строки) и `|-` (без него), комментарии `#` (отдельной строкой или
после значения через пробел), разделитель документов `---`. Скаляры — строка по умолчанию; целое (`12`, `-3`),
дробное (`1.5`, `-0.25`) и `true`/`false` — только в явной форме: `yes`, `null`, даты, `1e3`, восьмеричные —
строки. Якоря, ссылки, теги, flow-стиль (`[a, b]`, `{a: b}`), кавычки, табуляция — ошибка разбора с позицией.

Писатель выражает любую строку без кавычек: то, что при чтении стало бы не строкой или не тем текстом (число,
`true`, пустая, с переводом строки, с ` #`, с ведущим специальным символом, с пробелами по краям), пишется
блок-литералом. Читатель разбирает написанное в ту же структуру (круговой тест в contract-тестах).
"""

__all__ = ('StrictYamlError', 'loads', 'dumps', 'format_pair')

_INDENT_STEP = 2
_DOCUMENT_SEPARATOR = '---'
_SPECIAL_LEADING = frozenset('&*[{!"\'%@`|>')


#: Хвост блок-литерала (YAML «chomping»): `|-` — без перевода строки, `|` — один, `|+` — все.
_STRIP, _CLIP, _KEEP = 'strip', 'clip', 'keep'


class StrictYamlError(ValueError):
    """Текст вне строгого подмножества или неверная структура; `line` и `column` — с единицы."""

    def __init__(self, message, line, column=1):
        super().__init__(f'строка {line}, позиция {column}: {message}')
        self.line = line
        self.column = column


# --- чтение ---

class _Line:
    __slots__ = ('number', 'indent', 'text')

    def __init__(self, number, indent, text):
        self.number = number
        self.indent = indent
        self.text = text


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
        raise StrictYamlError(f'значение начинается с «{head}»: якоря, ссылки, теги, кавычки и flow-стиль вне '
                              f'подмножества', line, column)
    if value == 'true':
        return True
    if value == 'false':
        return False
    body = value[1:] if value[0] == '-' else value
    if body.isdigit() and body.isascii():
        return int(value)
    whole, dot, fraction = body.partition('.')
    if dot and whole.isdigit() and fraction.isdigit() and whole.isascii() and fraction.isascii():
        return float(value)
    return value


class _Reader:
    def __init__(self, raw, lines):
        self.raw = raw
        self.lines = lines
        self.position = 0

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

    def block(self, indent):
        """Узел на отступе `indent`: отображение или список — по первой строке."""
        line = self.structural(self.peek())
        if line.text.startswith('- ') or line.text == '-':
            return self.sequence(indent)
        return self.mapping(indent)

    def mapping(self, indent):
        out = {}
        while True:
            line = self.peek()
            if line is None or line.indent < indent:
                return out
            self.structural(line)
            if line.indent > indent:
                raise StrictYamlError('лишний отступ: строка не принадлежит ни одному ключу', line.number,
                                      line.indent + 1)
            if line.text.startswith('- ') or line.text == '-':
                raise StrictYamlError('элемент списка на уровне отображения', line.number, indent + 1)
            key, value = self.split_key(line)
            if key in out:
                raise StrictYamlError(f'ключ «{key}» повторяется', line.number, indent + 1)
            self.take()
            out[key] = self.value(value, line, indent)

    def split_key(self, line):
        text = line.text
        if text.endswith(':'):
            key, value = text[:-1], ''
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
        return key, value.strip()

    def value(self, value, line, indent):
        """Значение после `ключ:` — скаляр, блок-литерал или вложенный узел на следующих строках."""
        if value.startswith('|'):
            return self.literal(line, indent, *_literal_header(value, line))
        if value:
            return _scalar(_strip_comment(value), line.number, line.indent + len(line.text) - len(value) + 1)
        following = self.peek()
        if following is not None and following.indent > indent:
            return self.block(following.indent)
        return ''

    def sequence(self, indent):
        out = []
        while True:
            line = self.peek()
            if line is None or line.indent < indent:
                return out
            self.structural(line)
            if line.indent > indent:
                raise StrictYamlError('лишний отступ в списке', line.number, line.indent + 1)
            if not (line.text.startswith('- ') or line.text == '-'):
                raise StrictYamlError('ожидался элемент списка «- »', line.number, indent + 1)
            self.take()
            rest = line.text[2:].strip() if line.text != '-' else ''
            if not rest:
                following = self.peek()
                if following is not None and following.indent > indent:
                    out.append(self.block(following.indent))
                else:
                    out.append('')
                continue
            if rest.startswith('|'):
                out.append(self.literal(line, indent, *_literal_header(rest, line)))
                continue
            if self.looks_like_pair(rest):
                # Отображение внутри элемента: первая пара — на строке элемента, остальные — на отступе элемента + 2.
                item_indent = indent + 2
                self.lines.insert(self.position, _Line(line.number, item_indent, rest))
                out.append(self.mapping(item_indent))
                continue
            out.append(_scalar(_strip_comment(rest), line.number, indent + 3))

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
        last = start + lines
        while self.position < len(self.lines) and self.lines[self.position].number <= last:
            self.position += 1
        if chomp == _KEEP:
            return '\n'.join(content + [''] * (lines - len(content))) + ('\n' if lines else '')
        text = '\n'.join(content)
        return text + '\n' if chomp == _CLIP and content else text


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
            reader = _Reader(raw, lines)
            first = lines[0]
            if first.indent != 0:
                raise StrictYamlError('документ начинается с отступа', first.number + offset, first.indent + 1)
            try:
                document = reader.block(0)
            except StrictYamlError as error:
                raise StrictYamlError(str(error).split(': ', 1)[1], error.line + offset, error.column) from None
            rest = reader.peek()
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
