# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нормализация текста для сравнения — утилита ядра (концепт 040 §6 «Функции нормализации текста для сравнения»).

Операции подготовки текста к сравнению, устойчивые к обходу фильтров: регистр, замены по парам (по очереди и
одновременно), обрезка крайних символов, схлопывание повторов, смена раскладки ЙЦУКЕН ↔ QWERTY, унификация скобок,
замена визуально одинаковых букв латиницы и кириллицы и «хитрой» пунктуации на простую. Чистые функции без
регулярных выражений; `normalize(text, операции)` выполняет список операций по порядку. Фундамент утверждений
`str.norm.*` (каталог 042_builtin §4).
"""

# --- раскладка ---

_EN_KEYS = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>?"
_RU_KEYS = "ёйцукенгшщзхъфывапролджэячсмитьбю.ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
_EN_TO_RU = dict(zip(_EN_KEYS, _RU_KEYS))
_RU_TO_EN = dict(zip(_RU_KEYS, _EN_KEYS))

# --- гомоглифы: латиница ↔ кириллица, визуально одинаковые ---

_LATIN = 'ABCEHKMOPTXYaceopxy'
_CYRILLIC = 'АВСЕНКМОРТХУасеорху'
_TO_CYRILLIC = dict(zip(_LATIN, _CYRILLIC))
_TO_LATIN = dict(zip(_CYRILLIC, _LATIN))

#: Пунктуация, похожая на простую: кавычки, апострофы, тире, пробелы, запятые, точки.
_PUNCTUATION = {}
for _char in '«»„“”‟″〝〞＂':
    _PUNCTUATION[_char] = '"'
for _char in '‘’‛′‹›＇`´':
    _PUNCTUATION[_char] = "'"
for _char in '‐‑‒–—―−﹣－':
    _PUNCTUATION[_char] = '-'
for _char in '               　\t':
    _PUNCTUATION[_char] = ' '
for _char in '‚，、﹐':
    _PUNCTUATION[_char] = ','
for _char in '．。﹒':
    _PUNCTUATION[_char] = '.'
_PUNCTUATION['…'] = '...'
del _char

_OPEN_BRACKETS = '([{'
_CLOSE_BRACKETS = ')]}'
_BRACKET_TARGETS = {'round': ('(', ')'), 'square': ('[', ']'), 'curly': ('{', '}')}

#: Умолчания концепта 040 §6.
DEFAULT_TRIM_CHARS = ' \t'
DEFAULT_DEDUPE_CHARS = ' \t"\''
DEFAULT_YO_PAIRS = (('Ё', 'Е'), ('ё', 'е'))


def cased(text, mode):
    """Регистр: `lower`, `upper` или `casefold` (вид для сравнения без учёта регистра: «ß» → «ss»)."""
    if mode == 'lower':
        return text.lower()
    if mode == 'upper':
        return text.upper()
    if mode == 'casefold':
        return text.casefold()
    raise ValueError(f'регистр — lower, upper или casefold, получено {mode!r}')


def replaced_in_order(text, pairs):
    """Замены подстрок по очереди: каждая пара применяется к результату предыдущей."""
    for old, new in pairs:
        if old:
            text = text.replace(old, new)
    return text


def translated_at_once(text, pairs):
    """Одновременные замены (типографика): на каждой позиции — длиннейшее совпадение, цепочек нет (а→б, б→в
    превращают «аб» в «бв», а не в «вв»)."""
    table = sorted(((old, new) for old, new in pairs if old), key=lambda pair: len(pair[0]), reverse=True)
    out, index = [], 0
    while index < len(text):
        for old, new in table:
            if text.startswith(old, index):
                out.append(new)
                index += len(old)
                break
        else:
            out.append(text[index])
            index += 1
    return ''.join(out)


def trimmed(text, mode='both', chars=DEFAULT_TRIM_CHARS):
    if mode == 'leading':
        return text.lstrip(chars)
    if mode == 'trailing':
        return text.rstrip(chars)
    if mode == 'both':
        return text.strip(chars)
    raise ValueError(f'обрезка — leading, trailing или both, получено {mode!r}')


def deduped(text, chars=DEFAULT_DEDUPE_CHARS):
    """Повтор одного и того же символа из набора подряд → один символ."""
    out = []
    for char in text:
        if out and char == out[-1] and char in chars:
            continue
        out.append(char)
    return ''.join(out)


def layout_switched(text, target):
    """Смена раскладки: `ru` — набранное в английской раскладке в русскую; `en` — наоборот; `opposite` — обе."""
    if target == 'ru':
        return ''.join(_EN_TO_RU.get(char, char) for char in text)
    if target == 'en':
        return ''.join(_RU_TO_EN.get(char, char) for char in text)
    if target == 'opposite':
        return ''.join(_EN_TO_RU.get(char) or _RU_TO_EN.get(char, char) for char in text)
    raise ValueError(f'раскладка — en, ru или opposite, получено {target!r}')


def brackets_unified(text, target):
    try:
        opening, closing = _BRACKET_TARGETS[target]
    except KeyError:
        raise ValueError(f'скобки — round, square или curly, получено {target!r}') from None
    table = {ord(char): opening for char in _OPEN_BRACKETS}
    table.update({ord(char): closing for char in _CLOSE_BRACKETS})
    return text.translate(table)


def homoglyphs_unified(text, target, unify_punctuation=True):
    """Визуально одинаковые буквы → алфавит `target` (`cyrillic` / `latin`); опционально — простая пунктуация."""
    if target == 'cyrillic':
        table = _TO_CYRILLIC
    elif target == 'latin':
        table = _TO_LATIN
    else:
        raise ValueError(f'алфавит — cyrillic или latin, получено {target!r}')
    out = []
    for char in text:
        char = table.get(char, char)
        if unify_punctuation:
            char = _PUNCTUATION.get(char, char)
        out.append(char)
    return ''.join(out)


OPERATIONS = {'cased': cased, 'replaced_in_order': replaced_in_order, 'translated_at_once': translated_at_once,
              'trimmed': trimmed, 'deduped': deduped, 'layout_switched': layout_switched,
              'brackets_unified': brackets_unified, 'homoglyphs_unified': homoglyphs_unified}


def normalize(text, operations):
    """Выполнить операции по порядку: `(имя, {параметры})`."""
    for name, options in operations:
        text = OPERATIONS[name](text, **options)
    return text
