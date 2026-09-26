# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `str.*` (каталог 042_builtin §3; концепт 042 «Утверждения для строк»).

Регулярных выражений нет (гейт распространяется и на ядро): шаблон `*`/`?` — свой сопоставитель с одной точкой
отката (O(n·m) в худшем случае, без экспоненты); слова, числа, разбиение по разделителям — свои сканеры.
Регистр — параметр `case_sensitive` (умолчание — важен), «е=ё» — `yo_equals_ye`. Невозможный диапазон `−1..0`
принимается как «ноль» (идиома концепта).
"""
from kernel.rules import kit, reasons
from kernel.rules.builtin._base import (CS, BuiltinSpec, P, Why, prose_function, composite, expect, fold, in_range,
                                        is_str, leaf)
from kernel.rules.errors import AssertionUnavailableError

# --- сканеры ---


def _wildcard_tokens(pattern):
    tokens = []
    escaped = False
    for char in pattern:
        if escaped:
            tokens.append(char)
            escaped = False
        elif char == '\\':
            escaped = True
        elif char == '*':
            if not tokens or tokens[-1] is not STAR:
                tokens.append(STAR)
        elif char == '?':
            tokens.append(ANY)
        else:
            tokens.append(char)
    if escaped:
        tokens.append('\\')
    return tokens


class _Wild:
    __slots__ = ('name',)

    def __init__(self, name):
        self.name = name


STAR = _Wild('*')
ANY = _Wild('?')


def wildcard_match(text, pattern, case_sensitive=True):
    """`*` — любая последовательность, `?` — один символ, `\\` экранирует; целиком строка."""
    tokens = _wildcard_tokens(fold(pattern, case_sensitive))
    text = fold(text, case_sensitive)
    t = p = 0
    star_token = star_text = -1
    while t < len(text):
        if p < len(tokens) and tokens[p] is not STAR and (tokens[p] is ANY or tokens[p] == text[t]):
            t += 1
            p += 1
        elif p < len(tokens) and tokens[p] is STAR:
            star_token, star_text = p, t
            p += 1
        elif star_token >= 0:
            star_text += 1
            t = star_text
            p = star_token + 1
        else:
            return False
    while p < len(tokens) and tokens[p] is STAR:
        p += 1
    return p == len(tokens)


def _word_char(char):
    return char.isalnum() or char == '_'


def words(text):
    """Слова: подряд идущие буквы, цифры и `_` (концепт 042); остальное — разделители."""
    out = []
    start = None
    for index, char in enumerate(text):
        if _word_char(char):
            if start is None:
                start = index
        elif start is not None:
            out.append(text[start:index])
            start = None
    if start is not None:
        out.append(text[start:])
    return out


def split_by(text, separators):
    """Разбить по любому из разделителей (длиннейший — первым); пустые части сохраняются."""
    seps = sorted({sep for sep in separators if sep}, key=len, reverse=True)
    if not seps:
        return [text]
    parts, start, index = [], 0, 0
    while index < len(text):
        for sep in seps:
            if text.startswith(sep, index):
                parts.append(text[start:index])
                index += len(sep)
                start = index
                break
        else:
            index += 1
    parts.append(text[start:])
    return parts


def _scan_number(text, index):
    """Число с позиции `index` (знак, цифры, дробная часть) → `(значение, конец)` или `None`."""
    begin = index
    if index < len(text) and text[index] in '+-':
        if index + 1 >= len(text) or not text[index + 1].isdigit() or (index > 0 and _word_char(text[index - 1])):
            return None
        index += 1
    if index >= len(text) or not text[index].isdigit():
        return None
    while index < len(text) and text[index].isdigit():
        index += 1
    fractional = False
    if index + 1 < len(text) and text[index] == '.' and text[index + 1].isdigit():
        fractional = True
        index += 1
        while index < len(text) and text[index].isdigit():
            index += 1
    token = text[begin:index]
    return (float(token) if fractional else int(token)), index, fractional


def numbers_and_text(text):
    """Чередование «текст / число»: список фрагментов (строки и числа)."""
    out, index, start = [], 0, 0
    while index < len(text):
        found = _scan_number(text, index) if (text[index].isdigit() or text[index] in '+-') else None
        if found is None:
            index += 1
            continue
        if index > start:
            out.append(text[start:index])
        value, index, fractional = found
        out.append((value, fractional))
        start = index
    if start < len(text):
        out.append(text[start:])
    return out


def _is_number_literal(text):
    """Строгая запись числа: знак, цифры, дробная часть, экспонента — без пробелов, `_`, inf и nan."""
    index = 0
    if text[:1] in ('+', '-'):
        index = 1
    digits = 0
    while index < len(text) and text[index].isdigit():
        index += 1
        digits += 1
    fractional = False
    if index < len(text) and text[index] == '.':
        fractional = True
        index += 1
        while index < len(text) and text[index].isdigit():
            index += 1
            digits += 1
    if digits == 0:
        return None
    exponent = False
    if index < len(text) and text[index] in 'eE':
        exponent = True
        index += 1
        if index < len(text) and text[index] in '+-':
            index += 1
        start = index
        while index < len(text) and text[index].isdigit():
            index += 1
        if index == start:
            return None
    if index != len(text):
        return None
    return float(text) if fractional or exponent else int(text)


# --- пути (переносимые правила: POSIX и Windows) ---

_WINDOWS_RESERVED = frozenset(['con', 'prn', 'aux', 'nul'] + [f'com{i}' for i in range(1, 10)] +
                              [f'lpt{i}' for i in range(1, 10)])
_FORBIDDEN_PATH_CHARS = frozenset('<>"|?*')


def _drive(path):
    return len(path) >= 2 and path[1] == ':' and path[0].isascii() and path[0].isalpha()


def is_absolute_path(path):
    if path.startswith('/') or path.startswith('\\\\'):
        return True
    return _drive(path) and len(path) >= 3 and path[2] in '/\\'


def is_valid_path(path):
    if not path or len(path) > 32767:
        return False
    body = path
    if _drive(path):
        body = path[2:]
    elif path.startswith('\\\\'):
        body = path[2:]
    if ':' in body:
        return False
    for char in body:
        if ord(char) < 32 or char in _FORBIDDEN_PATH_CHARS:
            return False
    for part in body.replace('\\', '/').split('/'):
        if part in ('', '.', '..'):
            continue
        if part.endswith((' ', '.')):
            return False
        if part.split('.')[0].casefold() in _WINDOWS_RESERVED:
            return False
    return True


def has_repeating_pattern(text, min_repeats, max_repeats, min_len, max_len):
    """Есть ли максимальный (не продлеваемый) повтор блока длины L∈[min_len, max_len] с числом повторов в
    [min_repeats, max_repeats]. Для фиксированной длины L — счётчик совпадений `s[j] == s[j+L]` подряд: серия из c
    совпадений даёт (c + L) // L повторов блока."""
    n = len(text)
    for length in range(max(min_len, 1), min(max_len, n) + 1):
        run = 0
        for j in range(n - length + 1):
            if j + length < n and text[j] == text[j + length]:
                run += 1
                continue
            repeats = (run + length) // length
            if repeats >= 2 and min_repeats <= repeats <= max_repeats:
                return True
            if repeats == 1 and min_repeats <= 1 <= max_repeats:
                return True
            run = 0
    return False


# --- листья ---

def _str_leaf(name, schema, ru, en, test, sync=True):
    @leaf(name, schema, ru, en, sync=sync)
    def body(argument, **params):
        if not is_str(argument):
            return expect('str', argument)
        return test(argument, **params)
    return body


str_length_in_range = _str_leaf('str.length_in_range', (P('min', 'int'), P('max', 'int')),
                                'длина строки от {min} до {max} символов', 'string length from {min} to {max} characters',
                                lambda s, **b: in_range(len(s), b['min'], b['max']))
str_matches_wildcard = _str_leaf('str.matches_wildcard', (P('pattern', 'str'),), 'подходит под шаблон «{pattern}»',
                                 'matches the wildcard «{pattern}»', lambda s, pattern: wildcard_match(s, pattern))
str_value_in = _str_leaf('str.value_in', (P('values', 'str_list'), CS, P('yo_equals_ye', 'bool', False)),
                         'равна одной из строк: {values}{_cs}{_yo}', 'equals one of: {values}{_cs}{_yo}',
                         lambda s, values, case_sensitive, yo_equals_ye: fold(s, case_sensitive, yo_equals_ye) in
                         {fold(value, case_sensitive, yo_equals_ye) for value in values})
str_starts_with = _str_leaf('str.starts_with', (P('prefix', 'str'), CS), 'начинается с «{prefix}»{_cs}',
                            'starts with «{prefix}»{_cs}',
                            lambda s, prefix, case_sensitive: fold(s, case_sensitive).startswith(fold(prefix, case_sensitive)))
str_ends_with = _str_leaf('str.ends_with', (P('suffix', 'str'), CS), 'оканчивается на «{suffix}»{_cs}',
                          'ends with «{suffix}»{_cs}',
                          lambda s, suffix, case_sensitive: fold(s, case_sensitive).endswith(fold(suffix, case_sensitive)))
str_contains = _str_leaf('str.contains', (P('fragment', 'str'), CS), 'содержит «{fragment}»{_cs}',
                         'contains «{fragment}»{_cs}',
                         lambda s, fragment, case_sensitive: fold(fragment, case_sensitive) in fold(s, case_sensitive))
str_chars_only_from = _str_leaf('str.chars_only_from', (P('chars', 'str'), CS), 'состоит только из символов «{chars}»{_cs}',
                                'consists only of the characters «{chars}»{_cs}',
                                lambda s, chars, case_sensitive: set(fold(s, case_sensitive)) <= set(fold(chars, case_sensitive)))
str_contains_none_of_chars = _str_leaf('str.contains_none_of_chars', (P('chars', 'str'), CS),
                                       'не содержит ни одного из символов «{chars}»{_cs}',
                                       'contains none of the characters «{chars}»{_cs}',
                                       lambda s, chars, case_sensitive: not set(fold(s, case_sensitive)) &
                                       set(fold(chars, case_sensitive)))
str_contains_any_of_chars = _str_leaf('str.contains_any_of_chars', (P('chars', 'str'), CS),
                                      'содержит хотя бы один из символов «{chars}»{_cs}',
                                      'contains at least one of the characters «{chars}»{_cs}',
                                      lambda s, chars, case_sensitive: bool(set(fold(s, case_sensitive)) &
                                                                            set(fold(chars, case_sensitive))))


def _tiles(text, fragments):
    """Можно ли собрать строку целиком из фрагментов (динамика по позициям, O(n·k·L))."""
    parts = [fragment for fragment in set(fragments) if fragment]
    reachable = [False] * (len(text) + 1)
    reachable[0] = True
    for index in range(len(text)):
        if not reachable[index]:
            continue
        for fragment in parts:
            if text.startswith(fragment, index):
                reachable[index + len(fragment)] = True
    return reachable[len(text)]


str_fragments_only_from = _str_leaf('str.fragments_only_from', (P('fragments', 'str_list'), CS),
                                    'составлена только из фрагментов: {fragments}{_cs}',
                                    'is made only of the fragments: {fragments}{_cs}',
                                    lambda s, fragments, case_sensitive: _tiles(
                                        fold(s, case_sensitive), [fold(f, case_sensitive) for f in fragments]),
                                    sync=False)
str_contains_none_of = _str_leaf('str.contains_none_of', (P('fragments', 'str_list'), CS),
                                 'не содержит ни одного из фрагментов: {fragments}{_cs}',
                                 'contains none of the fragments: {fragments}{_cs}',
                                 lambda s, fragments, case_sensitive: not any(
                                     fold(f, case_sensitive) in fold(s, case_sensitive) for f in fragments))
str_contains_any_of = _str_leaf('str.contains_any_of', (P('fragments', 'str_list'), CS),
                                'содержит хотя бы один из фрагментов: {fragments}{_cs}',
                                'contains at least one of the fragments: {fragments}{_cs}',
                                lambda s, fragments, case_sensitive: any(
                                    fold(f, case_sensitive) in fold(s, case_sensitive) for f in fragments))
str_is_prefix_of = _str_leaf('str.is_prefix_of', (P('string', 'str'), CS), 'является началом строки «{string}»{_cs}',
                             'is a prefix of «{string}»{_cs}',
                             lambda s, string, case_sensitive: fold(string, case_sensitive).startswith(fold(s, case_sensitive)))
str_is_suffix_of = _str_leaf('str.is_suffix_of', (P('string', 'str'), CS), 'является концом строки «{string}»{_cs}',
                             'is a suffix of «{string}»{_cs}',
                             lambda s, string, case_sensitive: fold(string, case_sensitive).endswith(fold(s, case_sensitive)))
str_is_substring_of = _str_leaf('str.is_substring_of', (P('string', 'str'), CS), 'содержится в строке «{string}»{_cs}',
                                'is contained in «{string}»{_cs}',
                                lambda s, string, case_sensitive: fold(s, case_sensitive) in fold(string, case_sensitive))
str_is_relative_path = _str_leaf('str.is_relative_path', (), 'относительный путь', 'a relative path',
                                 lambda s: bool(s) and not is_absolute_path(s) and not _drive(s))
str_is_absolute_path = _str_leaf('str.is_absolute_path', (), 'абсолютный путь', 'an absolute path', is_absolute_path)
str_is_valid_path = _str_leaf('str.is_valid_path', (), 'допустимый путь', 'a valid path', is_valid_path)
str_has_repeating_pattern = _str_leaf(
    'str.has_repeating_pattern', (P('min_repeats', 'int'), P('max_repeats', 'int'), P('min_pattern_len', 'int'),
                                  P('max_pattern_len', 'int')),
    'есть повтор фрагмента длиной {min_pattern_len}–{max_pattern_len} символов от {min_repeats} до {max_repeats} раз подряд',
    'has a fragment of {min_pattern_len}–{max_pattern_len} characters repeated {min_repeats} to {max_repeats} times in a row',
    lambda s, min_repeats, max_repeats, min_pattern_len, max_pattern_len: has_repeating_pattern(
        s, min_repeats, max_repeats, min_pattern_len, max_pattern_len), sync=False)


def _prefix_until_in(s, marker, values, case_sensitive):
    position = s.find(marker) if marker else -1
    if position < 0:
        return Why(f'подстроки «{marker}» нет', f'substring «{marker}» not found')
    head = fold(s[:position], case_sensitive)
    return head in {fold(value, case_sensitive) for value in values}


def _suffix_from_last_in(s, marker, values, case_sensitive):
    position = s.rfind(marker) if marker else -1
    if position < 0:
        return Why(f'подстроки «{marker}» нет', f'substring «{marker}» not found')
    tail = fold(s[position + len(marker):], case_sensitive)
    return tail in {fold(value, case_sensitive) for value in values}


str_prefix_until_in = _str_leaf('str.prefix_until_in', (P('marker', 'str'), P('values', 'str_list'), CS),
                                'всё до первого «{marker}» — одно из: {values}{_cs}',
                                'everything before the first «{marker}» is one of: {values}{_cs}', _prefix_until_in)
str_suffix_from_last_in = _str_leaf('str.suffix_from_last_in', (P('marker', 'str'), P('values', 'str_list'), CS),
                                    'всё после последнего «{marker}» — одно из: {values}{_cs}',
                                    'everything after the last «{marker}» is one of: {values}{_cs}', _suffix_from_last_in)


# --- асинхронный вид: токены (функция токенов — менеджер мультимодальности, заход 1.11) ---

def _token_schema():
    return (P('min', 'int'), P('max', 'int'))


def _no_cache(argument, **params):
    return False


def _token_body(argument, **params):
    return False


async def _token_unavailable(argument, **params):
    raise AssertionUnavailableError('подсчёт токенов — функция менеджера мультимодальности (арх 043 §7, заход 1.11): '
                                    'в этом ядре её ещё нет')


def token_spec(name, schema, ru, en):
    """Асинхронный вид токен-утверждений (каталог v26.53-z): мгновенный ответ — только из готового кеша токенов."""
    return BuiltinSpec(name, _token_body, schema, True, ru, prose_function(ru, 'ru'), prose_function(en, 'en'),
                       can_run_sync=_no_cache, body_async=_token_unavailable)


str_token_count_in_range = token_spec('str.token_count_in_range', _token_schema(), 'примерно от {min} до {max} токенов',
                                      'approximately {min} to {max} tokens')


# --- составные ---

def _str_composite(name, schema, ru, en, sync=True):
    def decorate(function):
        @composite(name, schema, ru, en, sync=sync)
        def body(argument, ctx, **params):
            if not is_str(argument):
                return kit.fail(ctx, 'ожидалась строка', 'a string was expected')
            return (yield from function(argument, ctx, **params))
        return body
    return decorate


def _fold_chars(text):
    """Посимвольный casefold с сохранением длины (позиции совпадений переносятся на исходную строку)."""
    return ''.join(char.casefold()[:1] or char for char in text)


def _replace_all(text, old, new, case_sensitive):
    if not old:
        return text
    if case_sensitive:
        return text.replace(old, new)
    folded, needle = _fold_chars(text), _fold_chars(old)
    out, index = [], 0
    while True:
        found = folded.find(needle, index)
        if found < 0:
            out.append(text[index:])
            return ''.join(out)
        out.append(text[index:found])
        out.append(new)
        index = found + len(old)


@_str_composite('str.with_replacements', (P('pairs', 'str_pairs'), CS, P('inner', 'assertion')),
                'после замен {pairs}{_cs} верно: {inner}', 'after replacements {pairs}{_cs}: {inner}')
def str_with_replacements(argument, ctx, pairs, case_sensitive, inner):
    text = argument
    for old, new in pairs:
        text = _replace_all(text, old, new, case_sensitive)
    return (yield from kit.transform(kit.limited(text, 'строка после замен'), inner, ctx,
                                     ('строки после замен', 'the string after replacements')))


_WORDS = ('слов', 'words')


def _word_items(argument, inner, ctx):
    english = ctx.language == 'en'
    for word in kit.limited(words(argument), 'слова строки'):
        yield (f'word {word!r}' if english else f'слово «{word}»'), inner, word


@_str_composite('str.each_word', (P('inner', 'assertion'),), 'для каждого слова верно: {inner}',
                'for every word: {inner}')
def str_each_word(argument, ctx, inner):
    return (yield from kit.quantify(_word_items(argument, inner, ctx), inner, kit.EACH, 0, ctx, _WORDS))


@_str_composite('str.at_least_n_words', (P('n', 'int'), P('inner', 'assertion')),
                'хотя бы для {n} слов верно: {inner}', 'for at least {n} words: {inner}')
def str_at_least_n_words(argument, ctx, n, inner):
    return (yield from kit.quantify(_word_items(argument, inner, ctx), inner, kit.AT_LEAST, n, ctx, _WORDS))


@_str_composite('str.at_most_n_words', (P('n', 'int'), P('inner', 'assertion')),
                'не более чем для {n} слов верно: {inner}', 'for at most {n} words: {inner}')
def str_at_most_n_words(argument, ctx, n, inner):
    return (yield from kit.quantify(_word_items(argument, inner, ctx), inner, kit.AT_MOST, n, ctx, _WORDS))


_PARTS = ('подстрок', 'substrings')


def _part_items(argument, separators, inner, ctx):
    english = ctx.language == 'en'
    for index, part in enumerate(kit.limited(split_by(argument, separators), 'подстроки'), 1):
        yield (f'part #{index} {part!r}' if english else f'подстрока №{index} «{part}»'), inner, part


@_str_composite('str.split_each', (P('separators', 'str_list'), P('inner', 'assertion')),
                'если разбить по разделителям {separators}, для каждой части верно: {inner}',
                'split by {separators}, every part: {inner}')
def str_split_each(argument, ctx, separators, inner):
    return (yield from kit.quantify(_part_items(argument, separators, inner, ctx), inner, kit.EACH, 0, ctx, _PARTS))


@_str_composite('str.split_at_least_n', (P('separators', 'str_list'), P('n', 'int'), P('inner', 'assertion')),
                'если разбить по разделителям {separators}, хотя бы для {n} частей верно: {inner}',
                'split by {separators}, at least {n} parts: {inner}')
def str_split_at_least_n(argument, ctx, separators, n, inner):
    return (yield from kit.quantify(_part_items(argument, separators, inner, ctx), inner, kit.AT_LEAST, n, ctx, _PARTS))


@_str_composite('str.split_none', (P('separators', 'str_list'), P('inner', 'assertion')),
                'если разбить по разделителям {separators}, ни для одной части не верно: {inner}',
                'split by {separators}, no part: {inner}')
def str_split_none(argument, ctx, separators, inner):
    return (yield from kit.quantify(_part_items(argument, separators, inner, ctx), inner, kit.NONE, 0, ctx, _PARTS))


@_str_composite('str.split_nth_asserts', (P('separators', 'str_list'), P('n', 'int'), P('from_end', 'bool', False),
                                          P('inner', 'assertion')),
                lambda p: f'если разбить по разделителям {", ".join(p["separators"])}, для {p["n"]}-й части '
                          f'{"с конца" if p["from_end"] else "с начала"} верно: {p["inner"]}',
                lambda p: f'split by {", ".join(p["separators"])}, part #{p["n"]} '
                          f'{"from the end" if p["from_end"] else "from the start"}: {p["inner"]}')
def str_split_nth_asserts(argument, ctx, separators, n, from_end, inner):
    parts = split_by(argument, separators)
    if not 1 <= n <= len(parts):
        return kit.fail(ctx, f'частей {len(parts)}, части №{n} нет', f'{len(parts)} parts, no part #{n}')
    part = parts[-n] if from_end else parts[n - 1]
    return (yield from kit.transform(part, inner, ctx, (f'части №{n}', f'part #{n}')))


@_str_composite('str.numbers_as_list', (P('kind', 'choice', 'any', ('int', 'float', 'any')), P('inner', 'assertion')),
                'для списка чисел строки (вид: {kind}) верно: {inner}', 'for the list of numbers ({kind}) in the string: {inner}')
def str_numbers_as_list(argument, ctx, kind, inner):
    found = [item for item in numbers_and_text(argument) if isinstance(item, tuple)]
    values = [value for value, fractional in found
              if kind == 'any' or (kind == 'float') == fractional]
    return (yield from kit.transform(kit.limited(values, 'числа строки'), inner, ctx,
                                     ('списка чисел строки', 'the list of numbers')))


@_str_composite('str.alternation_as_list', (P('inner', 'assertion'),),
                'для списка фрагментов «текст / число» верно: {inner}', 'for the text/number fragments: {inner}')
def str_alternation_as_list(argument, ctx, inner):
    fragments = [item[0] if isinstance(item, tuple) else item for item in numbers_and_text(argument)]
    return (yield from kit.transform(kit.limited(fragments, 'фрагменты строки'), inner, ctx,
                                     ('фрагментов «текст / число»', 'the text/number fragments')))


def _between(text, start_marker, end_marker, position=0):
    start = text.find(start_marker, position)
    if start < 0:
        return None
    start += len(start_marker)
    end = text.find(end_marker, start)
    if end < 0:
        return None
    return text[start:end]


@_str_composite('str.slice_between', (P('start_marker', 'str'), P('end_marker', 'str'), P('inner', 'assertion')),
                'для фрагмента между «{start_marker}» и «{end_marker}» верно: {inner}',
                'for the fragment between «{start_marker}» and «{end_marker}»: {inner}')
def str_slice_between(argument, ctx, start_marker, end_marker, inner):
    fragment = _between(argument, start_marker, end_marker)
    if fragment is None:
        return kit.fail(ctx, f'нет фрагмента между «{start_marker}» и «{end_marker}»',
                        f'no fragment between «{start_marker}» and «{end_marker}»')
    return (yield from kit.transform(fragment, inner, ctx, ('фрагмента', 'the fragment')))


@_str_composite('str.slice_after', (P('anchors', 'str_list'), P('start_marker', 'str'), P('end_marker', 'str'),
                                    P('inner', 'assertion')),
                'после якорей {anchors} для фрагмента между «{start_marker}» и «{end_marker}» верно: {inner}',
                'after anchors {anchors}, for the fragment between «{start_marker}» and «{end_marker}»: {inner}')
def str_slice_after(argument, ctx, anchors, start_marker, end_marker, inner):
    position = 0
    for anchor in anchors:
        found = argument.find(anchor, position)
        if found < 0:
            return kit.fail(ctx, f'якоря «{anchor}» нет', f'anchor «{anchor}» not found')
        position = found + len(anchor)
    fragment = _between(argument, start_marker, end_marker, position)
    if fragment is None:
        return kit.fail(ctx, f'нет фрагмента между «{start_marker}» и «{end_marker}»',
                        f'no fragment between «{start_marker}» and «{end_marker}»')
    return (yield from kit.transform(fragment, inner, ctx, ('фрагмента', 'the fragment')))


@_str_composite('str.as_number', (P('inner', 'assertion'),), 'строка — число, и для него верно: {inner}',
                'the string is a number and: {inner}')
def str_as_number(argument, ctx, inner):
    value = _is_number_literal(argument)
    if value is None:
        return kit.fail(ctx, f'строка {reasons.short_repr(argument, 60)} — не число',
                        f'string {reasons.short_repr(argument, 60)} is not a number')
    return (yield from kit.transform(value, inner, ctx, ('числа из строки', 'the number')))


SPECS = (str_length_in_range, str_token_count_in_range, str_matches_wildcard, str_value_in, str_with_replacements,
         str_each_word, str_at_least_n_words, str_at_most_n_words, str_starts_with, str_ends_with, str_contains,
         str_chars_only_from, str_contains_none_of_chars, str_contains_any_of_chars, str_fragments_only_from,
         str_contains_none_of, str_contains_any_of, str_is_prefix_of, str_is_suffix_of, str_is_substring_of,
         str_is_relative_path, str_is_absolute_path, str_is_valid_path, str_has_repeating_pattern,
         str_prefix_until_in, str_suffix_from_last_in, str_split_each, str_split_at_least_n, str_split_none,
         str_split_nth_asserts, str_numbers_as_list, str_alternation_as_list, str_slice_between, str_slice_after,
         str_as_number)
