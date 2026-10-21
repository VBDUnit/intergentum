# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Колея YAML (ТЗ 2.3 §2.6б): эталонный вызов системы — `tool: имя` и аргументы парами верхнего уровня, многострочные
— блок-литералом `|` / `|-`, вложения — именами по строке, нагрузка тула высшего порядка — следующим документом после
`---` (генератор ядра `kernel_generate_tool_call_text_atomic`). Без дефектов разбирается ровно эталон.

Терпит с дефектом `yaml_indent`: табы в отступах, многострочное значение без `|` (продолжение строк отступом).
Значения в кавычках — законный YAML, без дефекта. Вложенных отображений в аргументах нет: такое значение — текстом."""
from modules.recognizer.detector.model import FAIL_NO_NAME, FAIL_SYNTAX, YAML_INDENT, Defect, ParseFailure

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


def parse_documents(text, budget):
    """Документы вызова → список `(имя, аргументы-пары, дефекты)`; первый ключ документа — `tool`."""
    defects = []
    if '\t' in text:
        defects.append(Defect(YAML_INDENT, 'табы'))
        text = text.replace('\t', '    ')
    documents = []
    current = None
    lines = text.split('\n')
    i = 0
    while i < len(lines):
        budget.charge()
        line = lines[i].rstrip('\r')
        stripped = line.strip()
        if stripped == '---':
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
        while block and not block[-1].strip():
            block.pop()
        if rest in ('|', '|-', '|+'):
            value = _dedent(block)
            if rest == '|':
                value += '\n'
        elif rest:
            if block:
                defects.append(Defect(YAML_INDENT, 'многострочное без |'))
                value = '\n'.join([_unquote(rest)] + [item.strip() for item in block])
            else:
                value = _unquote(rest)
        else:
            items = [item.strip() for item in block]
            if items and all(item.startswith('- ') or item == '-' for item in items if item):
                value = '\n'.join(item[2:].strip() for item in items if item)
            else:
                value = _dedent(block)
        current[1].append((key, value))
    if not documents:
        raise ParseFailure(FAIL_NO_NAME)
    return [(name, tuple(arguments), tuple(defects)) for name, arguments in documents]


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
    while i < len(lines):
        line = lines[i].rstrip('\r')
        stripped = line.strip()
        if blank and stripped != '---' and not line.startswith((' ', '\t')):
            break                                    # после пустой строки «Итог: …» — уже проза, не аргумент
        if stripped == '---':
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
            continue
        blank = False
        if line.startswith((' ', '\t')) or _key_of(line) is not None:
            i += 1
            end = i
            continue
        break
    return end
