# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декодеры диалектов (ТЗ 2.3 §2.6б): XML-параметры (Qwen3-Coder, MiniMax, теги с именем тула) и Mistral v11+ — к паре
«имя, аргументы»; пятая колея не заводится. Форматы, которые приводятся к колее строкой настроек (Gemma, GLM), —
нормализации `detector/normalize.py`, не здесь.

Каждый декодер: `decode_*(text, budget, max_nesting)` → `(имя, аргументы-пары, дефекты)` либо `ParseFailure`.
Аргументы — строки, как их написала модель; число и структура — текстом (вердикт Р25). Поиск — буквальный
(`str.find`), регулярок нет."""
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import (FAIL_NO_NAME, FAIL_SYNTAX, FAIL_TRUNCATED, GLUED_ARGUMENTS,
                                               MISSING_CLOSE_TAG, Defect, ParseFailure)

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
    name_end = text.find('>', start)
    if name_end < 0:
        raise ParseFailure(FAIL_TRUNCATED, 'имя функции оборвано')
    name = text[start + len('<function='):name_end].strip()
    if not name:
        raise ParseFailure(FAIL_NO_NAME)
    body_end = text.find('</function>', name_end)
    defects = []
    if body_end < 0:
        body_end = len(text)
        defects.append(Defect(MISSING_CLOSE_TAG, '</function>'))
    arguments = []
    i = name_end + 1
    while True:
        budget.charge()
        at = text.find('<parameter=', i, body_end)
        if at < 0:
            break
        key_end = text.find('>', at)
        if key_end < 0 or key_end > body_end:
            raise ParseFailure(FAIL_TRUNCATED, 'имя параметра оборвано')
        key = text[at + len('<parameter='):key_end].strip()
        close = text.find('</parameter>', key_end, body_end)
        following = text.find('<parameter=', key_end, body_end)
        if close >= 0 and (following < 0 or close < following):
            value, i = text[key_end + 1:close], close + len('</parameter>')
        else:
            stop = following if following >= 0 else body_end
            value, i = text[key_end + 1:stop], stop
            defects.append(Defect(MISSING_CLOSE_TAG, '</parameter>'))
        arguments.append((key, _strip_value(value)))
    return name, tuple(arguments), tuple(defects)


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
    arguments = []
    i = tag_end + 1
    while True:
        budget.charge()
        at = text.find('<parameter name=', i, body_end)
        if at < 0:
            break
        key, after = _quoted_attribute(text, at + len('<parameter name='))
        open_end = text.find('>', after)
        if open_end < 0:
            raise ParseFailure(FAIL_TRUNCATED, 'тег параметра оборван')
        close = text.find('</parameter>', open_end, body_end)
        if close < 0:
            following = text.find('<parameter name=', open_end, body_end)
            stop = following if following >= 0 else body_end
            arguments.append((key, _strip_value(text[open_end + 1:stop])))
            defects.append(Defect(MISSING_CLOSE_TAG, '</parameter>'))
            i = stop
            continue
        arguments.append((key, _strip_value(text[open_end + 1:close])))
        i = close + len('</parameter>')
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


def decode_xml_generic(text, known, budget):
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
    body = stripped[i + 1:close]
    arguments = []
    j = 0
    while True:
        budget.charge()
        at = body.find('<', j)
        if at < 0:
            break
        key, k = _name_at(body, at + 1)
        if not key or k >= len(body) or body[k] != '>':
            break
        end = body.find(f'</{key}>', k)
        if end < 0:
            raise ParseFailure(FAIL_TRUNCATED, f'тег {key} не закрыт')
        arguments.append((key, _strip_value(body[k + 1:end])))
        j = end + len(key) + 3
    return name, tuple(arguments), tuple(defects)


def glued(arguments, schema_names):
    """GLM: значение, в хвосте которого приклеен ключ следующего аргумента схемы (`…path<arg_value>src/main.js`),
    расклеивается, если имя — известный недостающий аргумент схемы (Tumble-Code #813); иначе — как есть."""
    present = {key for key, _ in arguments}
    out = []
    defects = []
    for key, value in arguments:
        if isinstance(value, str) and '<arg_value>' in value:
            head, _, tail = value.rpartition('<arg_value>')
            for candidate in schema_names:
                if candidate not in present and head.endswith(candidate):
                    out.append((key, head[:-len(candidate)].rstrip('\n')))
                    out.append((candidate, tail))
                    present.add(candidate)
                    defects.append(Defect(GLUED_ARGUMENTS, candidate))
                    break
            else:
                out.append((key, value))
            continue
        out.append((key, value))
    return tuple(out), tuple(defects)
