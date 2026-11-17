# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Колея YAML (ТЗ 2.3 §2.6б): эталонный вызов системы — `tool: имя` и аргументы парами верхнего уровня, многострочные
— блок-литералом `|` / `|-`, вложения — именами по строке, нагрузка тула высшего порядка — следующим документом после
`---` (генератор ядра `kernel_generate_tool_call_text_atomic`). Без дефектов разбирается ровно эталон.

Блок-литерал — как печатает ядро (К7): индикатор отступа `|2`, хвост `|-` / `|` / `|+`; строки из пробелов, табы
внутри значения и `---` с отступом — содержимое; разделитель документов — `---` с нулевой колонки.

Терпит с дефектом `yaml_indent`: табы в отступах, многострочное значение без `|` (продолжение строк отступом).
Значения в кавычках — законный YAML, без дефекта. Блочные коллекции сохраняют структуру: проверка вида аргумента
принадлежит запуску, а не колее; явный блок-литерал всегда остаётся текстом."""
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import (FAIL_BUDGET, FAIL_NESTING, FAIL_NO_NAME, FAIL_SYNTAX,
                                               YAML_INDENT, Defect, ParseFailure)

NAME_KEY = 'tool'


def _unquote(value):
    if len(value) >= 2 and value[0] == value[-1] == '"':
        body = value[1:-1]
        return body.replace('\\"', '"').replace('\\n', '\n').replace('\\t', '\t').replace('\\\\', '\\')
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _key_of(line):
    """`ключ: значение` верхнего уровня → `(ключ, остаток)` или `None`."""
    if not line or line[0] in ' \t-#':
        return None
    colon = line.find(':')
    if colon <= 0:
        return None
    key = line[:colon]
    if ' ' in key.strip() or key != key.strip():
        return None
    rest = line[colon + 1:]
    if rest and rest[0] not in ' \t':
        return None
    return key, rest.strip()


def parse_documents(text, budget, max_nesting):
    """Документы вызова → список `(имя, аргументы-пары, дефекты)`; первый ключ документа — `tool`."""
    defects = []
    lines = text[:-1].split('\n') if text.endswith('\n') else text.split('\n')   # за последним «\n» строки нет
    if any(line.startswith('\t') for line in lines):
        defects.append(Defect(YAML_INDENT, 'табы'))     # таб в отступе — модель; таб внутри значения — содержимое
        lines = [_untab(line) for line in lines]
    documents = []
    current = None
    i = 0
    while i < len(lines):
        budget.charge()
        line = lines[i].rstrip('\r')
        stripped = line.strip()
        if line.rstrip() == '---':
            current = None
            i += 1
            continue
        if not stripped or stripped.startswith('#'):
            i += 1
            continue
        pair = _key_of(line)
        if pair is None:
            raise ParseFailure(FAIL_SYNTAX, f'строка {i + 1} — не «ключ: значение»')
        key, rest = pair
        if current is None:
            if key != NAME_KEY or not rest:
                raise ParseFailure(FAIL_NO_NAME)
            current = [_unquote(rest), []]
            documents.append(current)
            i += 1
            continue
        i += 1
        block = []
        while i < len(lines):
            budget.charge()
            following = lines[i].rstrip('\r')
            if following.strip() and not following.startswith((' ', '\t')):
                break
            block.append(following)
            i += 1
        header = _literal_header(rest)
        if header is not None:
            value = _literal(block, *header)
        elif rest:
            while block and not block[-1].strip():
                block.pop()
            if block:
                defects.append(Defect(YAML_INDENT, 'многострочное без |'))
                value = '\n'.join([_unquote(rest)] + [item.strip() for item in block])
            else:
                value = _unquote(rest)
        else:
            while block and not block[-1].strip():
                block.pop()
            value = _block_value(block, budget, max_nesting, defects)
        current[1].append((key, value))
    if not documents:
        raise ParseFailure(FAIL_NO_NAME)
    return [(name, tuple(arguments), tuple(defects)) for name, arguments in documents]


def _block_value(block, budget, remaining, defects):
    """Блочная коллекция по отступам; скалярное продолжение остаётся текстом.

    Использует ту же грамматику пар и литералов, что документ вызова. Ни имён аргументов,
    ни схем тулов здесь нет. Глубина и работа ограничены бюджетами детектора.
    """
    lines = _dedent(block).split('\n')
    budget.charge(len(lines))
    first = next((line for line in lines if line.strip() and not line.startswith('#')), '')
    sequence = first == '-' or first.startswith('- ')
    if not sequence and _key_of(first) is None:
        return _dedent(block)
    if remaining <= 0:
        raise ParseFailure(FAIL_NESTING)
    result = [] if sequence else {}
    i = 0
    while i < len(lines):
        budget.charge()
        line = lines[i]
        i += 1
        if not line.strip() or line.startswith('#'):
            continue
        if sequence:
            if not (line == '-' or line.startswith('- ')):
                raise ParseFailure(FAIL_SYNTAX, 'ожидался элемент списка YAML')
            key, rest = None, line[1:].strip()
        else:
            pair = _key_of(line)
            if pair is None:
                raise ParseFailure(FAIL_SYNTAX, 'ожидалась пара отображения YAML')
            key, rest = pair
        child = []
        while i < len(lines) and (not lines[i].strip() or lines[i].startswith(' ')):
            budget.charge()
            child.append(lines[i])
            i += 1
        header = _literal_header(rest)
        if header is not None:
            value = _literal(child, *header)
        elif sequence and (_key_of(rest) is not None or rest == '-' or rest.startswith('- ')):
            # «- key: value» / «- - value» начинает коллекцию в элементе списка.
            value = _block_value(['  ' + rest] + child, budget, remaining - 1, defects)
        elif not rest:
            value = _block_value(child, budget, remaining - 1, defects)
        elif child and any(item.strip() for item in child):
            value = '\n'.join([_unquote(rest)] + [item.strip() for item in child]).rstrip('\n')
        else:
            value = _collection_scalar(rest, budget, remaining - 1, defects)
        if sequence:
            result.append(value)
        else:
            result[key] = value
    return result


def _collection_scalar(text, budget, remaining, defects):
    """Flow-коллекция внутри блочной — тем же бюджетированным парсером, что JSON-колея."""
    if text.startswith(('[', '{')):
        try:
            value, end, inner = loose_json.parse(text, 0, budget, remaining)
        except ParseFailure as error:
            if error.reason in (FAIL_BUDGET, FAIL_NESTING):
                raise
        else:
            if not text[end:].strip():
                defects.extend(inner)
                return value
    return _unquote(text)


def _untab(line):
    """Ведущие табы строки (отступ, который модель набила табами) — по четыре пробела; табы дальше — содержимое."""
    stripped = line.lstrip('\t')
    return '    ' * (len(line) - len(stripped)) + stripped


def _literal_header(rest):
    """Заголовок блок-литерала: `|` и необязательные цифра отступа и `-`/`+` в любом порядке (эталонная печать ядра,
    К7) → `(хвост, отступ или 0)`; не заголовок — `None`."""
    if not rest.startswith('|'):
        return None
    chomp, step = '', 0
    for ch in rest[1:]:
        if ch in '-+' and not chomp:
            chomp = ch
        elif ch in '123456789' and not step:
            step = int(ch)
        else:
            return None
    return chomp, step


def _literal(block, chomp, step):
    """Значение блок-литерала: отступ — по индикатору либо по первой непустой строке; строка из одних пробелов длиннее
    отступа — содержимое; хвост: `-` — без перевода строки, по умолчанию — один, `+` — все, как написаны."""
    if step:
        cut = step
        lines = [item[cut:] if len(item) > cut else ('' if not item.strip() else item.lstrip(' ')) for item in block]
    else:
        indents = [len(item) - len(item.lstrip(' ')) for item in block if item.strip()]
        cut = min(indents) if indents else 0
        lines = [item[cut:] if item.strip() else '' for item in block]
    total = len(lines)
    while lines and lines[-1] == '':
        lines.pop()
    if chomp == '+':
        return '\n'.join(lines + [''] * (total - len(lines))) + ('\n' if total else '')
    value = '\n'.join(lines)
    return value + '\n' if chomp == '' and lines else value


def _dedent(block):
    indents = [len(item) - len(item.lstrip(' ')) for item in block if item.strip()]
    cut = min(indents) if indents else 0
    return '\n'.join(item[cut:] if item.strip() else '' for item in block)


def block_end(lines, start, known):
    """Самолокализация: строка `start` — `tool: имя` известного тула; конец блока — индекс строки за ним. Блок идёт,
    пока строки — пары верхнего уровня, их продолжения отступом или `---` с новым `tool:`."""
    i = start + 1
    end = i
    blank = False
    keep = False                                     # текущее значение — `|+`: хвостовые пустые строки — его
    empty_literal = False                            # открыт блочный скаляр, а содержимого у него ещё нет
    while i < len(lines):
        line = lines[i].rstrip('\r')
        stripped = line.strip()
        if blank and stripped and line.rstrip() != '---' and not line.startswith((' ', '\t')):
            # После пустой строки «Итог: …» — уже проза, не аргумент. Кроме пустого блочного скаляра: генератор вызова
            # ядра печатает пустую строку как `ключ: |-` и пустую строку, следующая пара — ещё аргумент (письмо графов).
            if not (empty_literal and _key_of(line) is not None):
                break
        if line.rstrip() == '---':                   # разделитель документов — с нулевой колонки
            nxt = lines[i + 1].rstrip('\r') if i + 1 < len(lines) else ''
            pair = _key_of(nxt)
            if pair is None or pair[0] != NAME_KEY or known(_unquote(pair[1])) is None:
                break
            i += 2
            end = i
            continue
        if not stripped:
            blank = True
            i += 1
            if line:
                end = i                              # строка из пробелов — содержимое значения (индикатор `|2`)
            continue
        blank = False
        pair = None if line.startswith((' ', '\t')) else _key_of(line)
        if pair is not None:
            header = _literal_header(pair[1])
            keep = header is not None and header[0] == '+'
            empty_literal = header is not None
        else:
            empty_literal = False
        if line.startswith((' ', '\t')) or pair is not None:
            i += 1
            end = i
            continue
        break
    if keep:
        while end < len(lines) and not lines[end].strip():
            end += 1
    return end
