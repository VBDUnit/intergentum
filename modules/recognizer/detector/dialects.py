# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декодеры диалектов (ТЗ 2.3 §2.6б): XML-параметры (Qwen3-Coder, MiniMax, теги с именем тула) и Mistral v11+ — к паре
«имя, аргументы»; пятая колея не заводится. Форматы, которые приводятся к колее строкой настроек (Gemma, GLM), —
нормализации `detector/normalize.py`, не здесь.

Каждый декодер: `decode_*(text, budget, max_nesting)` → `(имя, аргументы-пары, дефекты)` либо `ParseFailure`.
Аргументы — строки, как их написала модель; число и структура — текстом (вердикт Р25). Поиск — буквальный
(`str.find`), регулярок нет."""
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import (FAIL_NO_NAME, FAIL_SYNTAX, FAIL_TRUNCATED, FOREIGN_ARGUMENTS,
                                               MISSING_CLOSE_TAG, MISSING_OPEN, TRAILING_TEXT, Defect,
                                               ParseFailure)

_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-:')


def _strip_value(text):
    """Значение тега: один ведущий и один хвостовой перевод строки — оформление, не данные (Qwen3-Coder)."""
    if text.startswith('\n'):
        text = text[1:]
    if text.endswith('\n'):
        text = text[:-1]
    return text


def _name_at(text, i):
    j = i
    while j < len(text) and text[j] in _NAME_CHARS:
        j += 1
    return text[i:j], j


def decode_xml_function(text, budget, max_nesting):
    """Qwen3-Coder / Qwen3.5+: `<function=ИМЯ>` + `<parameter=КЛЮЧ>значение</parameter>` … `</function>`.
    Незакрытый `<parameter=` закрывается следующим `<parameter=`, `</function>` или концом (дефект)."""
    start = text.find('<function=')
    if start < 0:
        raise ParseFailure(FAIL_SYNTAX, 'нет <function=')
    i = start + len('<function=')
    while i < len(text) and text[i] in ' \t':
        i += 1
    name, i = _name_at(text, i)
    if not name:
        raise ParseFailure(FAIL_NO_NAME)
    while i < len(text) and text[i] in ' \t':
        i += 1
    if i < len(text) and text[i] == '>':
        return _function_body(text, name, i, budget, (), max_nesting)
    if i >= len(text):
        raise ParseFailure(FAIL_TRUNCATED, 'имя функции оборвано')
    # Тег без `>` (трасса porridge): имя кончилось там, где кончились символы имени, — тело сразу за ним.
    return _function_body(text, name, i - 1, budget, (Defect(MISSING_CLOSE_TAG, '>'),), max_nesting)


def decode_xml_function_name_tag(text, known, budget, max_nesting):
    """Qwen3-Coder с испорченным открывающим тегом (трасса fir 2.3): имя тегом `<ИМЯ>` вместо `<function=ИМЯ>`,
    параметры `<parameter=КЛЮЧ>` и `</function>` — по колее. Имя обязано быть известным; иначе `None` — участок
    не этой колеи (разбирают дальше теги с именем тула)."""
    stripped = text.strip()
    name, i = _name_at(stripped, 1)
    if not stripped.startswith('<') or not name or i >= len(stripped) or stripped[i] != '>' or known(name) is None:
        return None
    if not stripped[i + 1:].lstrip().startswith('<parameter='):
        return None
    return _function_body(stripped, name, i, budget, (Defect(MISSING_OPEN, '<function='),), max_nesting)


def _function_body(text, name, name_end, budget, defects, max_nesting):
    """Тело колеи Qwen3-Coder после открывающего тега: параметры до `</function>` (или до конца — дефект)."""
    defects = list(defects)
    body_end = text.find('</function>', name_end)
    if body_end < 0:
        body_end = len(text)
        defects.append(Defect(MISSING_CLOSE_TAG, '</function>'))
    arguments, found = _body_arguments(text, name_end + 1, body_end, budget, NOTATION_QWEN, max_nesting)
    return name, arguments, tuple(defects) + found


def decode_xml_invoke(text, budget, max_nesting):
    """MiniMax: `<invoke name="ИМЯ">` + `<parameter name="КЛЮЧ">значение</parameter>` … `</invoke>`."""
    start = text.find('<invoke name=')
    if start < 0:
        raise ParseFailure(FAIL_SYNTAX, 'нет <invoke name=')
    name, after = _quoted_attribute(text, start + len('<invoke name='))
    tag_end = text.find('>', after)
    if tag_end < 0:
        raise ParseFailure(FAIL_TRUNCATED, 'тег invoke оборван')
    body_end = text.find('</invoke>', tag_end)
    defects = []
    if body_end < 0:
        body_end = len(text)
        defects.append(Defect(MISSING_CLOSE_TAG, '</invoke>'))
    arguments, found = _body_arguments(text, tag_end + 1, body_end, budget, NOTATION_MINIMAX, max_nesting)
    defects.extend(found)
    if not name:
        raise ParseFailure(FAIL_NO_NAME)
    return name, tuple(arguments), tuple(defects)


def _quoted_attribute(text, i):
    if i < len(text) and text[i] in '"\'':
        quote = text[i]
        end = text.find(quote, i + 1)
        if end < 0:
            raise ParseFailure(FAIL_TRUNCATED, 'атрибут оборван')
        return text[i + 1:end], end + 1
    name, end = _name_at(text, i)
    return name, end


def decode_mistral(text, budget, max_nesting):
    """Mistral: до v11 — JSON-массив `[{"name": …, "arguments": …}]`; v11+ — `ИМЯ[ARGS]{json}` подряд, без
    закрывающего: конец — конец первого полного JSON-значения, хвост — дефект. Возвращает список вызовов."""
    stripped = text.lstrip()
    if stripped.startswith('['):
        return None                                  # старая форма — колея JSON
    calls = []
    rest = text
    while True:
        budget.charge()
        rest = rest.lstrip()
        if rest.startswith('[TOOL_CALLS]'):
            rest = rest[len('[TOOL_CALLS]'):].lstrip()
        marker = rest.find('[ARGS]')
        if marker < 0:
            break
        name = rest[:marker].strip()
        if not name:
            raise ParseFailure(FAIL_NO_NAME)
        value, end, defects = loose_json.parse(rest, marker + len('[ARGS]'), budget, max_nesting)
        tail = rest[end:]
        more = tail.lstrip().startswith('[TOOL_CALLS]') or '[ARGS]' in tail
        if not more and tail.strip():
            from modules.recognizer.detector.model import TRAILING_TEXT
            defects = defects + (Defect(TRAILING_TEXT),)
        calls.append((name, value, defects))
        if not more:
            break
        rest = tail
    if not calls:
        raise ParseFailure(FAIL_SYNTAX, 'нет [ARGS]')
    return calls


def decode_xml_generic(text, known, budget, max_nesting):
    """Теги с именем тула (Cline / Roo): `<ИМЯ><ключ>значение</ключ>…</ИМЯ>`; имя обязано быть известным."""
    stripped = text.strip()
    if not stripped.startswith('<'):
        raise ParseFailure(FAIL_SYNTAX, 'не тег')
    name, i = _name_at(stripped, 1)
    if not name or i >= len(stripped) or stripped[i] != '>' or known(name) is None:
        raise ParseFailure(FAIL_NO_NAME)
    close = stripped.rfind(f'</{name}>')
    defects = []
    if close < 0:
        close = len(stripped)
        defects.append(Defect(MISSING_CLOSE_TAG, f'</{name}>'))
    arguments, found = _body_arguments(stripped, i + 1, close, budget, NOTATION_TAG, max_nesting)
    return name, arguments, tuple(defects) + found


#: Три записи аргументов XML-форматов (решение владельца 02.11): Qwen3-Coder, MiniMax, теги с именем тула (Cline).
NOTATION_QWEN = 'qwen'
NOTATION_MINIMAX = 'minimax'
NOTATION_TAG = 'tag'
_QWEN_OPEN = '<parameter='
_MINIMAX_OPEN = '<parameter name='
_PARAMETER_CLOSE = '</parameter>'


def _body_arguments(text, i, end, budget, own, max_nesting):
    """Тело XML-вызова любой из трёх обёрток → `(аргументы, дефекты)`: одна читалка на все (решения владельца 02.11 и
    03.11). По порядку: параметры-теги в любой из трёх записей; строки `ключ="значение"` (трассы ibis и baku); объект
    JSON (трасса porridge) — обе последние записи чужие всем трём обёрткам, дефект `foreign_arguments`; пустое тело —
    вызов без аргументов; иное — не вызов (молча пустого вызова из непустого тела нет)."""
    arguments, found = _tag_arguments(text, i, end, budget, own)
    if arguments:
        return arguments, found
    body = text[i:end]
    stripped = body.strip()
    if not stripped:
        return (), found
    lines = _attribute_lines(body, budget)
    if lines is not None:
        return lines, found + (Defect(FOREIGN_ARGUMENTS),)
    if not stripped.startswith('{'):
        raise ParseFailure(FAIL_SYNTAX, 'тело вызова — не параметры, не строки ключ="значение" и не объект JSON')
    value, stop, defects = loose_json.parse(stripped, 0, budget, max_nesting)
    if not isinstance(value, dict):
        raise ParseFailure(FAIL_SYNTAX, 'тело вызова — не объект JSON')
    found = found + tuple(defects) + (Defect(FOREIGN_ARGUMENTS),)
    if stripped[stop:].strip():
        found += (Defect(TRAILING_TEXT),)          # хвост после объекта (`</parameter>`)
    return tuple((str(key), item) for key, item in value.items()), found


_KEY_HEAD = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_')
_KEY_TAIL = _KEY_HEAD | frozenset('0123456789')


def _key_line(line):
    """Строка открывает аргумент `ключ="…`: ключ (латиница, цифры, `_`, не с цифры), `=`, кавычка → `(ключ, начало
    значения в строке)`; иначе `None`."""
    head = len(line) - len(line.lstrip(' \t'))
    j = head
    if j >= len(line) or line[j] not in _KEY_HEAD:
        return None
    while j < len(line) and line[j] in _KEY_TAIL:
        j += 1
    if not line.startswith('="', j):
        return None
    return line[head:j], j + 2


def _attribute_lines(body, budget):
    """Аргументы строками `ключ="значение"`, по строке на начало аргумента; значение — до последней кавычки перед
    следующей строкой-ключом или концом тела: переносы и кавычки внутри — его (как написала модель). Перед первой
    строкой-ключом — только пробелы, иначе не эта запись (`None`); значение без закрывающей кавычки — обрыв."""
    lines = body.split('\n')
    starts = []
    for index, line in enumerate(lines):
        budget.charge()
        found = _key_line(line)
        if found is not None:
            starts.append((index, found[0], found[1]))
        elif not starts and line.strip():
            return None
    if not starts:
        return None
    arguments = []
    for number, (index, key, offset) in enumerate(starts):
        stop = starts[number + 1][0] if number + 1 < len(starts) else len(lines)
        value = '\n'.join([lines[index][offset:]] + lines[index + 1:stop]).rstrip()
        if not value.endswith('"'):
            raise ParseFailure(FAIL_TRUNCATED, f'значение «{key}» без закрывающей кавычки')
        arguments.append((key, value[:-1]))
    return tuple(arguments)


def _tag_arguments(text, i, end, budget, own):
    """Аргументы XML-вызова в `text[i:end]` в любой из трёх записей → `(аргументы, дефекты)`. Модель смешивает обёртку
    одного формата с записью аргументов другого (трасса fir); общая читалка не теряет их, запись не своего формата
    (`own`) — дефект `foreign_arguments`. Незакрытый параметр (`<parameter…>`) закрывается следующим параметром или
    концом тела (дефект); незакрытый тег `<КЛЮЧ>` в своём формате — обрыв, в чужом — не аргумент."""
    arguments = []
    defects = []
    foreign = False
    while True:
        budget.charge()
        at = text.find('<', i, end)
        if at < 0:
            break
        if text.startswith(_MINIMAX_OPEN, at) or text.startswith(_QWEN_OPEN, at):
            notation = NOTATION_MINIMAX if text.startswith(_MINIMAX_OPEN, at) else NOTATION_QWEN
            if notation == NOTATION_MINIMAX:
                key, after = _quoted_attribute(text, at + len(_MINIMAX_OPEN))
                open_end = text.find('>', after, end)
            else:
                open_end = text.find('>', at, end)
                key = text[at + len(_QWEN_OPEN):open_end].strip() if open_end >= 0 else ''
            if open_end < 0:
                raise ParseFailure(FAIL_TRUNCATED, 'тег параметра оборван')
            close = text.find(_PARAMETER_CLOSE, open_end, end)
            following = _next_parameter(text, open_end, end)
            if close >= 0 and (following < 0 or close < following):
                value, i = text[open_end + 1:close], close + len(_PARAMETER_CLOSE)
            else:
                stop = following if following >= 0 else end
                value, i = text[open_end + 1:stop], stop
                defects.append(Defect(MISSING_CLOSE_TAG, _PARAMETER_CLOSE))
        else:
            key, k = _name_at(text, at + 1)
            if not key or k >= end or text[k] != '>':
                i = at + 1
                continue
            close = text.find(f'</{key}>', k, end)
            if close < 0:
                if own == NOTATION_TAG:
                    raise ParseFailure(FAIL_TRUNCATED, f'тег {key} не закрыт')
                i = k
                continue
            notation, value, i = NOTATION_TAG, text[k + 1:close], close + len(key) + 3
        foreign = foreign or notation != own
        arguments.append((key, _strip_value(value)))
    if foreign:
        defects.append(Defect(FOREIGN_ARGUMENTS))
    return tuple(arguments), tuple(defects)


def _next_parameter(text, i, end):
    found = [at for at in (text.find(_QWEN_OPEN, i, end), text.find(_MINIMAX_OPEN, i, end)) if at >= 0]
    return min(found) if found else -1
