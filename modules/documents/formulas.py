# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Формулы Excel в ячейках xlsx, которые пишут тулы модуля (решение владельца 03.11).

Формула в ячейке исполняется у того, кто откроет файл, — значит, это код, который агент кладёт на чужую машину. Поэтому:
- формулой значение становится только при явном режиме тула (`formulas=true`); без режима значение, начинающееся с
  «=», пишется текстом (создание книги) или правка отказывает (библиотека правки пишет такое значение только формулой);
- при режиме каждая функция формулы сверяется с белым списком `SAFE_FUNCTIONS` — одно место правды; ссылки на другие
  книги и файлы, адреса сети и DDE — отказ.

Разбор — простым сканером, без регулярных выражений: имя функции — идентификатор перед «(» вне строковых литералов.
Ячейки, которые библиотека создания пишет формулами, — ячейки markdown-таблиц `<md>` псевдо-html книги (`microooxml`:
сырой текст `<md>`, ячейка — между неэкранированными «|», «\\x» — экранирование, формула — ячейка, начинающаяся с «=»;
текст с «=» в начале — та же ячейка с апострофом впереди: `'=…`). Сканер повторяет ровно эти правила разметки, а то,
что он разобрать не смог, библиотека тоже не примет — это отказ, а не пропуск. Тела тулов и права роли берут перечень
отсюда."""
from modules.documents import engine

#: Функции, которые формула ячейки может вызывать: арифметика, статистика, логика, текст, даты, поиск внутри книги,
#: проверки значений, финансовая арифметика. Каждая считает только из своих аргументов и ячеек этой книги.
#: Не входят — и это осознанно: вынос данных и сеть (`WEBSERVICE`, `FILTERXML`, `HYPERLINK`, `IMPORTXML`,
#: `STOCKHISTORY`, `ENCODEURL`, `IMAGE`, `RTD`, `CUBE*`), ссылки, собранные из текста или смещением (`INDIRECT`,
#: `OFFSET`: так строится ссылка на другую книгу или файл в обход проверки), чтение среды (`INFO`, `CELL`), вызовы и
#: макросы (`CALL`, `REGISTER`, `REGISTER.ID`, `EXEC`, `EVALUATE`), свои функции книги (`LAMBDA`, `LET` и имена,
#: которые они вводят), случайность (`RAND`, `RANDBETWEEN`: документ меняется при каждом открытии).
SAFE_FUNCTIONS = frozenset((
    # арифметика и округление
    'SUM', 'SUMPRODUCT', 'SUMSQ', 'PRODUCT', 'ABS', 'INT', 'MOD', 'QUOTIENT', 'POWER', 'SQRT', 'EXP', 'LN', 'LOG',
    'LOG10', 'PI', 'SIGN', 'ROUND', 'ROUNDUP', 'ROUNDDOWN', 'MROUND', 'TRUNC', 'CEILING', 'CEILING.MATH', 'FLOOR',
    'FLOOR.MATH', 'EVEN', 'ODD', 'GCD', 'LCM', 'FACT', 'SIN', 'COS', 'TAN', 'ASIN', 'ACOS', 'ATAN', 'ATAN2',
    'DEGREES', 'RADIANS',
    # статистика
    'AVERAGE', 'AVERAGEA', 'MEDIAN', 'MODE', 'MODE.SNGL', 'MIN', 'MAX', 'MINA', 'MAXA', 'COUNT', 'COUNTA',
    'COUNTBLANK', 'COUNTIF', 'COUNTIFS', 'SUMIF', 'SUMIFS', 'AVERAGEIF', 'AVERAGEIFS', 'MINIFS', 'MAXIFS', 'LARGE',
    'SMALL', 'RANK', 'RANK.EQ', 'RANK.AVG', 'PERCENTILE', 'PERCENTILE.INC', 'PERCENTILE.EXC', 'QUARTILE',
    'QUARTILE.INC', 'QUARTILE.EXC', 'STDEV', 'STDEV.S', 'STDEV.P', 'STDEVP', 'VAR', 'VAR.S', 'VAR.P', 'VARP',
    'CORREL',
    # логика
    'IF', 'IFS', 'IFERROR', 'IFNA', 'AND', 'OR', 'NOT', 'XOR', 'TRUE', 'FALSE', 'SWITCH', 'CHOOSE',
    # текст
    'LEN', 'LEFT', 'RIGHT', 'MID', 'UPPER', 'LOWER', 'PROPER', 'TRIM', 'CLEAN', 'CONCAT', 'CONCATENATE', 'TEXTJOIN',
    'TEXT', 'VALUE', 'NUMBERVALUE', 'FIXED', 'FIND', 'SEARCH', 'SUBSTITUTE', 'REPLACE', 'REPT', 'EXACT', 'CHAR',
    'CODE',
    # даты и время (TODAY и NOW — часы машины, на которой книгу открыли)
    'DATE', 'TIME', 'TODAY', 'NOW', 'YEAR', 'MONTH', 'DAY', 'HOUR', 'MINUTE', 'SECOND', 'WEEKDAY', 'WEEKNUM',
    'ISOWEEKNUM', 'EDATE', 'EOMONTH', 'DATEDIF', 'DAYS', 'NETWORKDAYS', 'WORKDAY', 'DATEVALUE', 'TIMEVALUE',
    'YEARFRAC',
    # поиск внутри книги
    'VLOOKUP', 'HLOOKUP', 'XLOOKUP', 'LOOKUP', 'INDEX', 'MATCH', 'XMATCH', 'ROW', 'ROWS', 'COLUMN', 'COLUMNS',
    # проверки значений
    'ISBLANK', 'ISNUMBER', 'ISTEXT', 'ISNONTEXT', 'ISLOGICAL', 'ISERROR', 'ISERR', 'ISNA', 'ISEVEN', 'ISODD', 'NA',
    # финансовая арифметика
    'PMT', 'FV', 'PV', 'NPV', 'IRR', 'RATE', 'NPER',
))
#: Служебные приставки имён новых функций в файле xlsx (`_xlfn.XLOOKUP`): к белому списку сверяется имя без них.
FUTURE_PREFIXES = ('_XLFN.', '_XLWS.')
#: Длина формулы в тексте отказа: формула — данные агента, в отказе нужно узнаваемое начало, а не она целиком.
SHOWN_CHARS = 80

# Разметка псевдо-html библиотеки `microooxml` (`tokenize`, `_read_tag`, `_read_rawtext`): имена тегов, пробелы,
# элементы с сырым содержимым (`<md>` — таблица, `<blob>` — данные, внутри которых таблиц нет).
_NAME_START = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_')
_NAME_CHAR = _NAME_START | frozenset('0123456789-.')
_HTML_WS = frozenset(' \t\r\n\f')
_RAWTEXT = ('md', 'blob')
#: Внутри формулы: пробелы между именем функции и «(», знаки внешних ссылок вне литералов (`[книга]`, DDE `|`,
#: путь `\\`), знаки пути в имени листа в кавычках.
_FORMULA_WS = frozenset(' \t\r\n')
_EXTERNAL_CHARS = '[]|\\'
_PATH_IN_SHEET = '[]|\\/:'


def _shown(formula):
    return formula if len(formula) <= SHOWN_CHARS else formula[:SHOWN_CHARS] + '…'


def _quoted(text, start, quote):
    """Литерал в кавычках `quote` с удвоением внутри; `start` — позиция открывающей. → (содержимое, позиция после)."""
    out, i, n = [], start + 1, len(text)
    while i < n:
        if text[i] == quote:
            if i + 1 < n and text[i + 1] == quote:
                out.append(quote)
                i += 2
                continue
            return ''.join(out), i + 1
        out.append(text[i])
        i += 1
    return None, n


def function_name(name):
    """Имя функции для сверки с белым списком: без регистра и без служебных приставок файла xlsx."""
    upper = name.upper()
    changed = True
    while changed:
        changed = False
        for prefix in FUTURE_PREFIXES:
            if upper.startswith(prefix):
                upper, changed = upper[len(prefix):], True
    return upper


def check(formula):
    """Формула (`=…`) пропускается, только если каждая её функция из `SAFE_FUNCTIONS` и в ней нет внешних ссылок;
    иначе — `engine.Refusal` с причиной. Строковый литерал — данные: имена в нём функциями не считаются."""
    body = formula[1:] if formula.startswith('=') else formula
    i, n = 0, len(body)
    while i < n:
        char = body[i]
        if char == '"':
            literal, i = _quoted(body, i, '"')
            if literal is None:
                raise engine.Refusal('formula_broken', formula=_shown(formula))
            continue
        if char == "'":
            sheet, i = _quoted(body, i, "'")
            if sheet is None:
                raise engine.Refusal('formula_broken', formula=_shown(formula))
            if any(mark in sheet for mark in _PATH_IN_SHEET):
                raise engine.Refusal('formula_external', formula=_shown(formula), what=f"'{sheet}'")
            continue
        if char in _EXTERNAL_CHARS:
            raise engine.Refusal('formula_external', formula=_shown(formula), what=char)
        if char == ':' and body.startswith('//', i + 1):
            raise engine.Refusal('formula_external', formula=_shown(formula), what='://')
        if char.isalpha() or char == '_':
            end = i
            while end < n and (body[end].isalnum() or body[end] in '_.'):
                end += 1
            after = end
            while after < n and body[after] in _FORMULA_WS:
                after += 1
            if after < n and body[after] == '(' and function_name(body[i:end]) not in SAFE_FUNCTIONS:
                raise engine.Refusal('formula_function', formula=_shown(formula), name=body[i:end])
            i = end
            continue
        i += 1


# --- ячейки markdown-таблиц книги ---

def _malformed(error):
    raise engine.Refusal('formula_markup', error=error)


def _tag(src, i):
    """Тег с «<» в позиции `i` (правила `microooxml._read_tag`) → (позиция после, имя, открывающий ли без «/>»)."""
    n = len(src)
    i += 1
    closing = i < n and src[i] == '/'
    if closing:
        i += 1
    start = i
    if i >= n or src[i] not in _NAME_START:
        _malformed('expected tag name')
    while i < n and src[i] in _NAME_CHAR:
        i += 1
    name = src[start:i].lower()
    if closing:
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] != '>':
            _malformed(f'bad closing tag {name}')
        return i + 1, name, False
    while True:
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n:
            _malformed(f'unterminated tag {name}')
        if src[i] == '>':
            return i + 1, name, True
        if src[i] == '/':
            if i + 1 < n and src[i + 1] == '>':
                return i + 2, name, False
            _malformed(f'bad self-close in {name}')
        if src[i] not in _NAME_START:
            _malformed(f'bad attribute name in {name}')
        while i < n and src[i] in _NAME_CHAR:
            i += 1
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] != '=':
            _malformed(f'attribute without a quoted value in {name}')
        i += 1
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] not in ('"', "'"):
            _malformed(f'attribute value must be quoted in {name}')
        end = src.find(src[i], i + 1)
        if end == -1:
            _malformed(f'unterminated attribute value in {name}')
        i = end + 1


def _rawtext(src, i, tag):
    """Сырое содержимое элемента `tag` с позиции `i` до парного закрывающего (правила `microooxml._read_rawtext`:
    вложенность своего тега учитывается) → (содержимое, позиция после закрывающего)."""
    n, close, opening, depth, pos = len(src), f'</{tag}', f'<{tag}', 1, i
    while pos < n:
        found = src.find('<', pos)
        if found == -1:
            break
        if src.startswith(close, found):
            k = found + len(close)
            while k < n and src[k] in _HTML_WS:
                k += 1
            if k < n and src[k] == '>':
                depth -= 1
                if depth == 0:
                    return src[i:found], k + 1
                pos = k + 1
                continue
        if src.startswith(opening, found):
            after = found + len(opening)
            if after >= n or src[after] in _HTML_WS or src[after] in ('>', '/'):
                depth += 1
                pos = after
                continue
        pos = found + 1
    _malformed(f'unterminated <{tag}>')


def _cells(line):
    """Ячейки строки таблицы (правила `microooxml._split_row`): сырые, с отметкой «\\x00» у экранированных «^» и «<»."""
    text = line.strip()
    if text.startswith('|'):
        text = text[1:]
    if text.endswith('|') and not text.endswith('\\|'):
        text = text[:-1]
    cells, buffer, i, n = [], [], 0, len(text)
    while i < n:
        char = text[i]
        if char == '\\' and i + 1 < n:
            following = text[i + 1]
            buffer.append('\x00' + following if following in ('^', '<') else following)
            i += 2
            continue
        if char == '|':
            cells.append(''.join(buffer).strip())
            buffer = []
            i += 1
            continue
        buffer.append(char)
        i += 1
    cells.append(''.join(buffer).strip())
    return cells


def _value(cell):
    """Значение ячейки, по которому библиотека решает «формула ли» (`microooxml._classify`)."""
    return cell.replace('\x00', '').strip()


def _escaped(text):
    """Текст ячейки обратно в разметку строки таблицы: «\\», «|» и отмеченные «^», «<» — экранированием."""
    out, i, n = [], 0, len(text)
    while i < n:
        char = text[i]
        if char == '\x00' and i + 1 < n and text[i + 1] in ('^', '<'):
            out.append('\\' + text[i + 1])
            i += 2
            continue
        out.append('\\' + char if char in ('\\', '|') else char)
        i += 1
    return ''.join(out)


def _table(text, allow):
    """Содержимое `<md>`: при режиме — проверка каждой формулы; без режима — строки с формулами переписаны так, что
    те же ячейки становятся текстом (апостроф впереди)."""
    lines = text.split('\n')
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        cells = _cells(line)
        formulas = [_value(cell) for cell in cells if _value(cell).startswith('=')]
        if not formulas:
            continue
        if allow:
            for formula in formulas:
                check(formula)
            continue
        made = ["'" + _escaped(_value(cell)) if _value(cell).startswith('=') else _escaped(cell) for cell in cells]
        lines[index] = '| ' + ' | '.join(made) + ' |'
    return '\n'.join(lines)


def workbook(content, allow):
    """Псевдо-html книги xlsx перед сборкой: ячейки-формулы таблиц `<md>` при режиме `allow` проверены белым
    списком, без режима — превращены в текст. Остальная разметка не меняется."""
    out, i, n = [], 0, len(content)
    while i < n:
        found = content.find('<', i)
        if found == -1:
            break
        if content.startswith('<!--', found):
            end = content.find('-->', found + 4)
            if end == -1:
                _malformed('unterminated comment')
            out.append(content[i:end + 3])
            i = end + 3
            continue
        after, name, opening = _tag(content, found)
        out.append(content[i:after])
        i = after
        if opening and name in _RAWTEXT:
            raw, end = _rawtext(content, i, name)
            out.append(_table(raw, allow) if name == 'md' else raw)
            out.append(content[i + len(raw):end])
            i = end
    out.append(content[i:])
    return ''.join(out)


def cell_value(value, allow):
    """Значение правки ячейки (`edit_document`): формула — только при режиме и из белого списка; без режима значение
    с «=» в начале — отказ (библиотека правки записала бы его формулой, текстом она его не пишет)."""
    if isinstance(value, str) and value.startswith('='):
        if not allow:
            raise engine.Refusal('formula_mode', value=_shown(value))
        check(value)
    return value
