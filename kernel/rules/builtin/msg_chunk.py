# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `msg.*` и `chunk.*` (каталог 042_builtin §5–§6; навык `assertions` §7а).

Сообщение и чанк — живые объекты ядра; утверждения их только читают. Бинарный чанк: всё, что хватает шапки
(магические байты, размер), — синхронно (`try_read` над резидентной шапкой); всё, что требует тела целиком
(`chunk.equals_bytes`, `chunk.binary_asserts`, `chunk.content_asserts`), — асинхронный вид: мгновенный ответ, только
если тело в памяти (горячий блок), иначе чтение с диска асинхронно. Мета читается с фильтром областей по
идентичности вызывающего (арх 011). Возраст сообщения — от «сейчас» из контекста проверки.
"""
import datetime

from kernel.rules import kit, reasons
from kernel.rules.builtin._base import (CS, BuiltinSpec, P, Why, composite, expect, fold, in_range, is_binary_chunk,
                                        is_chunk, is_msg, is_text_chunk, leaf, proses, same)
from kernel.rules.builtin.str_ import words
from kernel.rules.builtin.tokens import chunk_token_count_in_range, msg_total_token_count_in_range
from kernel.rules.errors import AssertionCheckError
from kernel.rules.evaluation import NOT_READY
from kernel.rules.model import dt_now

_KIND = P('kind', 'choice', 'any', ('text', 'binary', 'any'))
_UNITS = {'sec': 1, 'min': 60, 'hour': 3600, 'day': 86400}
#: Заглушка бинарного чанка в склейке текста сообщения (msg.flattened_text_contains).
BINARY_STUB = '[binary]'


def _chunks(message, kind='any'):
    for chunk in message.chunks_non_atomic():
        if kind == 'any' or (kind == 'text') == is_text_chunk(chunk):
            yield chunk


def _texts(message):
    return [chunk.text for chunk in _chunks(message, 'text')]


def _visible_meta(meta):
    return {key.full: value for key, value in meta.pairs()}


def _head(chunk, size):
    """Первые `size` байт бинарного чанка из резидентной шапки; текстовый — UTF-8 его текста."""
    if is_text_chunk(chunk):
        return chunk.text.encode('utf-8')[:size]
    size = min(size, chunk.size)
    data = chunk.try_read(0, size)
    if data is None:
        raise AssertionCheckError(f'чанк {chunk.visible_name}: первые {size} байт не в памяти — магические байты '
                                  f'длиннее резидентной шапки блока')
    return bytes(data)


def _chunk_size(chunk, char_weight=4):
    return len(chunk.text) * char_weight if is_text_chunk(chunk) else chunk.size


def _has_magic(chunk, min_len, variants):
    size = len(chunk.text.encode('utf-8')) if is_text_chunk(chunk) else chunk.size
    if size < min_len:
        return False
    longest = max((len(variant) for variant in variants), default=0)
    head = _head(chunk, max(longest, 1))
    return any(head.startswith(variant) for variant in variants)


def _author_text(author):
    if author is None:
        return None
    return getattr(author, 'value', None) or str(author)


def _hint_matches(hint, mode, value, case_sensitive):
    if hint is None:
        return False
    hint, value = fold(hint, case_sensitive), fold(value, case_sensitive)
    if mode == 'equals':
        return hint == value
    if mode == 'starts_with':
        return hint.startswith(value)
    if mode == 'ends_with':
        return hint.endswith(value)
    return value in hint


def _contains(text, fragment, case_sensitive, whole_word):
    text, fragment = fold(text, case_sensitive), fold(fragment, case_sensitive)
    if not whole_word:
        return fragment in text
    return fragment in words(text)


def _msg_leaf(name, schema, ru, en, test, sync=True):
    @leaf(name, schema, ru, en, sync=sync)
    def body(argument, ctx, **params):
        if not is_msg(argument):
            return expect('msg', argument)
        return test(argument, ctx, **params)
    return body


# --- msg: листья ---

msg_has_chunks = _msg_leaf('msg.has_chunks', (), 'в сообщении есть чанки', 'the message has chunks',
                           lambda m, ctx: m.chunk_count_non_atomic() > 0)
msg_has_text_chunks = _msg_leaf('msg.has_text_chunks', (), 'в сообщении есть текстовые чанки', 'the message has text chunks',
                                lambda m, ctx: any(True for _ in _chunks(m, 'text')))
msg_has_binary_chunks = _msg_leaf('msg.has_binary_chunks', (), 'в сообщении есть бинарные чанки',
                                  'the message has binary chunks', lambda m, ctx: any(True for _ in _chunks(m, 'binary')))


def _chunk_counts(m, ctx, text_min, text_max, bin_min, bin_max):
    text = sum(1 for _ in _chunks(m, 'text'))
    binary = sum(1 for _ in _chunks(m, 'binary'))
    return in_range(text, text_min, text_max) and in_range(binary, bin_min, bin_max)


msg_chunk_count_in_range = _msg_leaf('msg.chunk_count_in_range', (P('text_min', 'int'), P('text_max', 'int'),
                                                                  P('bin_min', 'int'), P('bin_max', 'int')),
                                     'текстовых чанков от {text_min} до {text_max}, бинарных от {bin_min} до {bin_max}',
                                     'from {text_min} to {text_max} text chunks and {bin_min} to {bin_max} binary chunks',
                                     _chunk_counts)


def _author_is(m, ctx, name, case_sensitive):
    author = _author_text(m.author)
    if author is None:
        return Why('у сообщения нет автора', 'the message has no author')
    return fold(author, case_sensitive) == fold(name, case_sensitive)


msg_author_is = _msg_leaf('msg.author_is', (P('name', 'str'), CS), 'автор сообщения — «{name}»{_cs}',
                          'the message author is «{name}»{_cs}', _author_is)
msg_text_equals = _msg_leaf('msg.text_equals', (P('text', 'str'), CS), 'текст сообщения равен «{text}»{_cs}',
                            'the message text equals «{text}»{_cs}',
                            lambda m, ctx, text, case_sensitive: fold(''.join(_texts(m)), case_sensitive) ==
                            fold(text, case_sensitive))


def _stamp_test(compare):
    def test(m, ctx, value):
        if m.time is None:
            return Why('у сообщения нет метки времени (не лежит в ленте)', 'the message has no timestamp (not in a feed)')
        try:
            return compare(m.time, value)
        except TypeError:
            return Why('метки времени несравнимы: одна с часовым поясом, другая без', 'timestamps are incomparable')
    return test


msg_timestamp_after = _msg_leaf('msg.timestamp_after', (P('value', 'datetime'),), 'сообщение позже {value}',
                                'the message is later than {value}', _stamp_test(lambda t, v: t > v))
msg_timestamp_before = _msg_leaf('msg.timestamp_before', (P('value', 'datetime'),), 'сообщение раньше {value}',
                                 'the message is earlier than {value}', _stamp_test(lambda t, v: t < v))
msg_timestamp_equals = _msg_leaf('msg.timestamp_equals', (P('value', 'datetime'),), 'метка времени сообщения — {value}',
                                 'the message timestamp is {value}', _stamp_test(lambda t, v: t == v))


def _age_test(compare):
    def test(m, ctx, n, unit):
        if m.time is None:
            return Why('у сообщения нет метки времени (не лежит в ленте)', 'the message has no timestamp (not in a feed)')
        age = dt_now(ctx) - m.time
        limit = datetime.timedelta(seconds=float(n) * _UNITS[unit])
        return compare(age, limit)
    return test


_AGE = (P('n', 'number'), P('unit', 'choice', 'sec', tuple(_UNITS)))
msg_younger_than = _msg_leaf('msg.younger_than', _AGE, 'сообщение младше {n} {unit}', 'the message is younger than {n} {unit}',
                             _age_test(lambda age, limit: age < limit))
msg_older_than = _msg_leaf('msg.older_than', _AGE, 'сообщение старше {n} {unit}', 'the message is older than {n} {unit}',
                           _age_test(lambda age, limit: age > limit))
msg_has_meta_key = _msg_leaf('msg.has_meta_key', (P('key', 'str'),), 'в мете сообщения есть ключ «{key}»',
                             'the message meta has key «{key}»', lambda m, ctx, key: m.meta.find_visible(key)[0])


def _meta_value_matches(m, ctx, key, mode, value, case_sensitive):
    found, stored = m.meta.find_visible(key)
    if not found:
        return Why(f'в мете сообщения нет ключа «{key}»', f'the message meta has no key «{key}»')
    if mode == 'equals':
        return same(stored, value, case_sensitive)
    if not isinstance(stored, str) or not isinstance(value, str):
        return Why('содержит / начинается / оканчивается — только для строк', 'contains / starts / ends — strings only')
    stored, value = fold(stored, case_sensitive), fold(value, case_sensitive)
    if mode == 'contains':
        return value in stored
    if mode == 'starts_with':
        return stored.startswith(value)
    return stored.endswith(value)


msg_meta_value_matches = _msg_leaf('msg.meta_value_matches', (P('key', 'str'), P('mode', 'choice', 'equals', (
    'equals', 'contains', 'starts_with', 'ends_with')), P('value'), CS),
    'значение меты «{key}» — {mode} «{value}»{_cs}', 'meta value «{key}» — {mode} «{value}»{_cs}', _meta_value_matches)
msg_meta_equals = _msg_leaf('msg.meta_equals', (P('value'),), 'мета сообщения целиком равна {value}',
                            'the whole message meta equals {value}',
                            lambda m, ctx, value: same(_visible_meta(m.meta), value))
msg_has_content = _msg_leaf('msg.has_content', (), 'в сообщении есть содержимое', 'the message has content',
                            lambda m, ctx: any(_chunk_size(chunk, 1) > 0 for chunk in _chunks(m)))
msg_has_text_content = _msg_leaf('msg.has_text_content', (), 'в сообщении есть текст', 'the message has text content',
                                 lambda m, ctx: any(chunk.text for chunk in _chunks(m, 'text')))
msg_has_binary_content = _msg_leaf('msg.has_binary_content', (), 'в сообщении есть бинарное содержимое',
                                   'the message has binary content',
                                   lambda m, ctx: any(chunk.size > 0 for chunk in _chunks(m, 'binary')))
_WORD = P('whole_word', 'bool', False)
msg_has_text_chunk_containing = _msg_leaf(
    'msg.has_text_chunk_containing', (P('text', 'str'), CS, _WORD), 'есть текстовый чанк с «{text}»{_cs}',
    'a text chunk contains «{text}»{_cs}',
    lambda m, ctx, text, case_sensitive, whole_word: any(_contains(chunk_text, text, case_sensitive, whole_word)
                                                         for chunk_text in _texts(m)))


def _flattened(m):
    return ''.join(chunk.text if is_text_chunk(chunk) else BINARY_STUB for chunk in m.chunks_non_atomic())


msg_flattened_text_contains = _msg_leaf(
    'msg.flattened_text_contains', (P('text', 'str'), CS, _WORD),
    'текст сообщения (бинарные — заглушками) содержит «{text}»{_cs}',
    'the flattened message text contains «{text}»{_cs}',
    lambda m, ctx, text, case_sensitive, whole_word: _contains(_flattened(m), text, case_sensitive, whole_word))
msg_has_chunk_with_hint = _msg_leaf(
    'msg.has_chunk_with_hint', (P('mode', 'choice', 'equals', ('equals', 'starts_with', 'ends_with', 'contains')),
                                P('value', 'str'), CS),
    'есть чанк с подсказкой типа {mode} «{value}»{_cs}', 'a chunk has type hint {mode} «{value}»{_cs}',
    lambda m, ctx, mode, value, case_sensitive: any(_hint_matches(chunk.type_hint, mode, value, case_sensitive)
                                                    for chunk in _chunks(m)))


def _magic_chunks(m, min_len, magic):
    return [chunk for chunk in _chunks(m, 'binary') if chunk.size >= min_len and _has_magic(chunk, 0, (magic,))]


msg_has_binary_chunk_with_magic = _msg_leaf(
    'msg.has_binary_chunk_with_magic', (P('min_len', 'int'), P('magic', 'bytes')),
    'есть бинарный чанк не короче {min_len} байт, начинающийся с {magic}',
    'a binary chunk of at least {min_len} bytes starts with {magic}',
    lambda m, ctx, min_len, magic: bool(_magic_chunks(m, min_len, magic)))
msg_total_text_length_in_range = _msg_leaf(
    'msg.total_text_length_in_range', (P('min', 'int'), P('max', 'int'), P('excluded_chars', 'str', '')),
    'всего символов в тексте от {min} до {max}', 'total text characters from {min} to {max}',
    lambda m, ctx, excluded_chars, **b: in_range(
        sum(len(text) - sum(text.count(char) for char in set(excluded_chars)) for text in _texts(m)), b['min'], b['max']))
msg_total_binary_bytes_in_range = _msg_leaf(
    'msg.total_binary_bytes_in_range', (P('min', 'int'), P('max', 'int')), 'всего бинарных байт от {min} до {max}',
    'total binary bytes from {min} to {max}',
    lambda m, ctx, **b: in_range(sum(chunk.size for chunk in _chunks(m, 'binary')), b['min'], b['max']))
msg_total_bytes_in_range = _msg_leaf(
    'msg.total_bytes_in_range', (P('min', 'int'), P('max', 'int')), 'всего примерно от {min} до {max} байт (символ — 4 байта)',
    'approximately {min} to {max} bytes in total (a character is 4 bytes)',
    lambda m, ctx, **b: in_range(sum(_chunk_size(chunk) for chunk in _chunks(m)), b['min'], b['max']))


def _hints_only_from(m, ctx, values, also_allow, case_sensitive):
    allowed = {fold(value, case_sensitive) for value in values}
    for chunk in m.chunks_non_atomic():
        if also_allow == 'text' and is_text_chunk(chunk) or also_allow == 'binary' and is_binary_chunk(chunk):
            continue
        if chunk.type_hint is None or fold(chunk.type_hint, case_sensitive) not in allowed:
            return False
    return True


msg_chunk_hints_only_from = _msg_leaf(
    'msg.chunk_hints_only_from', (P('values', 'str_list'), P('also_allow', 'choice', 'none', ('none', 'text', 'binary')),
                                  P('case_sensitive', 'bool', False)),
    'подсказки типа всех чанков — из списка {values} (также разрешены: {also_allow}){_cs}',
    'every chunk type hint is one of {values} (also allowed: {also_allow}){_cs}', _hints_only_from)

# --- msg: составные ---

_CHUNKS = ('чанков сообщения', 'message chunks')


def _chunk_items(chunks, inner, ctx):
    english = ctx.language == 'en'
    for index, chunk in enumerate(chunks, 1):
        yield (f'chunk #{index} {chunk.visible_name}' if english else f'чанк №{index} {chunk.visible_name}'), inner, chunk


def _msg_quantifier(name, mode, ru, en, with_n=False, magic=False):
    schema = ((P('n', 'int'),) if with_n else ())
    schema += (P('min_len', 'int'), P('magic', 'bytes')) if magic else (_KIND,)
    schema += (P('inner', 'assertion'),)

    @composite(name, schema, ru, en)
    def body(argument, ctx, inner, n=0, kind='any', min_len=0, magic=None):
        if not is_msg(argument):
            return kit.fail(ctx, 'ожидалось сообщение', 'a message was expected')
        chunks = _magic_chunks(argument, min_len, magic) if magic is not None else list(_chunks(argument, kind))
        return (yield from kit.quantify(_chunk_items(chunks, inner, ctx), inner, mode, n, ctx, _CHUNKS))
    return body


msg_each_chunk = _msg_quantifier('msg.each_chunk', kit.EACH, 'для каждого чанка ({kind}) верно: {inner}',
                                 'for every {kind} chunk: {inner}')
msg_at_least_n_chunks = _msg_quantifier('msg.at_least_n_chunks', kit.AT_LEAST,
                                        'хотя бы для {n} чанков ({kind}) верно: {inner}',
                                        'for at least {n} {kind} chunks: {inner}', with_n=True)
msg_at_most_n_chunks = _msg_quantifier('msg.at_most_n_chunks', kit.AT_MOST, 'не более чем для {n} чанков ({kind}) верно: {inner}',
                                       'for at most {n} {kind} chunks: {inner}', with_n=True)
msg_each_binary_chunk_with_magic = _msg_quantifier(
    'msg.each_binary_chunk_with_magic', kit.EACH,
    'для каждого бинарного чанка не короче {min_len} байт с началом {magic} верно: {inner}',
    'for every binary chunk of at least {min_len} bytes starting with {magic}: {inner}', magic=True)
msg_at_least_n_binary_chunks_with_magic = _msg_quantifier(
    'msg.at_least_n_binary_chunks_with_magic', kit.AT_LEAST,
    'хотя бы для {n} бинарных чанков не короче {min_len} байт с началом {magic} верно: {inner}',
    'for at least {n} binary chunks of at least {min_len} bytes starting with {magic}: {inner}', with_n=True, magic=True)
msg_at_most_n_binary_chunks_with_magic = _msg_quantifier(
    'msg.at_most_n_binary_chunks_with_magic', kit.AT_MOST,
    'не более чем для {n} бинарных чанков не короче {min_len} байт с началом {magic} верно: {inner}',
    'for at most {n} binary chunks of at least {min_len} bytes starting with {magic}: {inner}', with_n=True, magic=True)


@composite('msg.meta_asserts', (P('inner', 'assertion'),), 'для меты сообщения верно: {inner}',
           'for the message meta: {inner}')
def msg_meta_asserts(argument, ctx, inner):
    if not is_msg(argument):
        return kit.fail(ctx, 'ожидалось сообщение', 'a message was expected')
    return (yield from kit.transform(_visible_meta(argument.meta), inner, ctx, ('меты сообщения', 'the message meta')))


# --- chunk: листья ---

def _chunk_leaf(name, schema, ru, en, test):
    @leaf(name, schema, ru, en)
    def body(argument, **params):
        if not is_chunk(argument):
            return expect('chunk', argument)
        return test(argument, **params)
    return body


chunk_is_empty = _chunk_leaf('chunk.is_empty', (), 'чанк пуст', 'the chunk is empty', lambda c: _chunk_size(c, 1) == 0)
chunk_is_text_with_length_in_range = _chunk_leaf(
    'chunk.is_text_with_length_in_range', (P('min', 'int'), P('max', 'int')), 'текстовый чанк от {min} до {max} символов',
    'a text chunk of {min} to {max} characters',
    lambda c, **b: is_text_chunk(c) and in_range(len(c.text), b['min'], b['max']))
chunk_is_binary_with_size_in_range = _chunk_leaf(
    'chunk.is_binary_with_size_in_range', (P('min', 'int'), P('max', 'int')), 'бинарный чанк от {min} до {max} байт',
    'a binary chunk of {min} to {max} bytes', lambda c, **b: is_binary_chunk(c) and in_range(c.size, b['min'], b['max']))


def _kind_ok(chunk, kind):
    return kind == 'any' or (kind == 'text') == is_text_chunk(chunk)


chunk_has_magic = _chunk_leaf(
    'chunk.has_magic', (_KIND, P('min_len', 'int'), P('magic_variants', 'bytes_list')),
    'чанк ({kind}) не короче {min_len} байт начинается с одного из: {magic_variants}',
    'a {kind} chunk of at least {min_len} bytes starts with one of: {magic_variants}',
    lambda c, kind, min_len, magic_variants: _kind_ok(c, kind) and _has_magic(c, min_len, magic_variants))
chunk_equals_text = _chunk_leaf('chunk.equals_text', (P('text', 'str'), CS), 'текстовый чанк равен «{text}»{_cs}',
                                'a text chunk equal to «{text}»{_cs}',
                                lambda c, text, case_sensitive: is_text_chunk(c) and
                                fold(c.text, case_sensitive) == fold(text, case_sensitive))
chunk_size_in_range = _chunk_leaf('chunk.size_in_range', (P('min', 'int'), P('max', 'int'), P('char_weight', 'int', 4)),
                                  'размер чанка от {min} до {max} байт (символ — {char_weight} байта)',
                                  'chunk size from {min} to {max} bytes (a character is {char_weight} bytes)',
                                  lambda c, char_weight, **b: in_range(_chunk_size(c, char_weight), b['min'], b['max']))


def _hint_or_magic(c, kind, min_len, magic_variants, hint_values, case_sensitive):
    if c.type_hint is not None and fold(c.type_hint, case_sensitive) in {fold(v, case_sensitive) for v in hint_values}:
        return True
    return _kind_ok(c, kind) and _has_magic(c, min_len, magic_variants)


chunk_has_magic_or_hint = _chunk_leaf(
    'chunk.has_magic_or_hint', (_KIND, P('min_len', 'int'), P('magic_variants', 'bytes_list'),
                                P('hint_values', 'str_list'), P('case_sensitive', 'bool', False)),
    'чанк начинается с одного из {magic_variants} или его подсказка типа — одна из {hint_values}{_cs}',
    'the chunk starts with one of {magic_variants} or its type hint is one of {hint_values}{_cs}', _hint_or_magic)

# --- chunk: тело целиком (асинхронный вид) ---

def _try_body(chunk):
    """Тело бинарного чанка из памяти или NOT_READY (холодное, слишком большое для синхронного чтения)."""
    try:
        data = chunk.try_read_all()
    except ValueError:
        return NOT_READY
    return NOT_READY if data is None else bytes(data)


def _equals_bytes_can(argument, bytes):
    if not is_binary_chunk(argument) or argument.size != len(bytes):
        return True                                      # ответ мгновенный: не тот вид или размер
    return _try_body(argument) is not NOT_READY


def _equals_bytes_result(argument, expected, data, ctx):
    if not is_chunk(argument):
        return reasons.unmet(ctx, argument, 'ожидался чанк') if ctx.wants_reason else False
    if not is_binary_chunk(argument):
        return kit.fail(ctx, 'чанк текстовый, а сравнение — с байтами', 'the chunk is text, compared with bytes')
    if data == expected:
        return True
    return kit.fail(ctx, f'чанк {argument.visible_name} ({argument.size} байт) не равен {expected[:16].hex(" ")}…',
                    f'chunk {argument.visible_name} ({argument.size} bytes) is not {expected[:16].hex(" ")}…')


def _equals_bytes_sync(argument, bytes, ctx):
    data = _try_body(argument) if is_binary_chunk(argument) and argument.size == len(bytes) else None
    return _equals_bytes_result(argument, bytes, data, ctx)


async def _equals_bytes_async(argument, bytes, ctx):
    data = None
    if is_binary_chunk(argument) and argument.size == len(bytes):
        data = bytes_type(await argument.read_all_async())
    return _equals_bytes_result(argument, bytes, data, ctx)


bytes_type = bytes
chunk_equals_bytes = BuiltinSpec(
    'chunk.equals_bytes', _equals_bytes_sync, (P('bytes', 'bytes'),), True, 'бинарный чанк равен набору байт',
    proses('бинарный чанк равен байтам {bytes}', 'a binary chunk equal to bytes {bytes}'),
    can_run_sync=_equals_bytes_can, body_async=_equals_bytes_async)


def _body_fetch(chunk):
    return kit.fetch(lambda: _try_body(chunk), chunk.read_all_async, f'тело бинарного чанка {chunk.visible_name}')


@composite('chunk.text_asserts', (P('inner', 'assertion'),), 'текстовый чанк, и для его текста верно: {inner}',
           'a text chunk whose text satisfies: {inner}')
def chunk_text_asserts(argument, ctx, inner):
    if not is_text_chunk(argument):
        return kit.fail(ctx, 'ожидался текстовый чанк', 'a text chunk was expected')
    return (yield from kit.transform(argument.text, inner, ctx, ('текста чанка', 'the chunk text')))


@composite('chunk.binary_asserts', (P('inner', 'assertion'),), 'бинарный чанк, и для его байт верно: {inner}',
           'a binary chunk whose bytes satisfy: {inner}', awaits=True)
def chunk_binary_asserts(argument, ctx, inner):
    if not is_binary_chunk(argument):
        return kit.fail(ctx, 'ожидался бинарный чанк', 'a binary chunk was expected')
    data = yield _body_fetch(argument)
    return (yield from kit.transform(bytes(data), inner, ctx, ('байт чанка', 'the chunk bytes')))


@composite('chunk.content_asserts', (P('inner_binary', 'assertion'), P('inner_text', 'assertion')),
           'если чанк бинарный — {inner_binary}; если текстовый — {inner_text}',
           'if the chunk is binary — {inner_binary}; if text — {inner_text}', awaits=True)
def chunk_content_asserts(argument, ctx, inner_binary, inner_text):
    if is_text_chunk(argument):
        return (yield from kit.transform(argument.text, inner_text, ctx, ('текста чанка', 'the chunk text')))
    if not is_binary_chunk(argument):
        return kit.fail(ctx, 'ожидался чанк', 'a chunk was expected')
    data = yield _body_fetch(argument)
    return (yield from kit.transform(bytes(data), inner_binary, ctx, ('байт чанка', 'the chunk bytes')))


@composite('chunk.hint_asserts', (P('inner', 'assertion'),), 'для подсказки типа чанка верно: {inner}',
           'for the chunk type hint: {inner}')
def chunk_hint_asserts(argument, ctx, inner):
    if not is_chunk(argument):
        return kit.fail(ctx, 'ожидался чанк', 'a chunk was expected')
    if argument.type_hint is None:
        return kit.fail(ctx, 'у чанка нет подсказки типа', 'the chunk has no type hint')
    return (yield from kit.transform(argument.type_hint, inner, ctx, ('подсказки типа', 'the type hint')))


@composite('chunk.meta_asserts', (P('inner', 'assertion'),), 'для меты чанка верно: {inner}', 'for the chunk meta: {inner}')
def chunk_meta_asserts(argument, ctx, inner):
    if not is_chunk(argument):
        return kit.fail(ctx, 'ожидался чанк', 'a chunk was expected')
    return (yield from kit.transform(_visible_meta(argument.meta), inner, ctx, ('меты чанка', 'the chunk meta')))


_ATTACHMENTS = ('вложений', 'attachments')


@composite('chunk.each_asserts', (P('min', 'int'), P('max', 'int'), P('inner', 'assertion')),
           'вложений от {min} до {max}, и для каждого верно: {inner}',
           'from {min} to {max} attachments, each: {inner}')
def chunk_each_asserts(argument, ctx, inner, **bounds):
    """Аргумент-вложения тула: один чанк — одно вложение, кортеж или список — набор (так их отдаёт проверке
    распознаватель); число — в диапазоне, каждое — чанк, для каждого верно `inner` (ТЗ 02.11, разбор прав)."""
    if is_chunk(argument):
        items = (argument,)
    elif isinstance(argument, (list, tuple)):
        items = tuple(argument)
    else:
        return kit.fail(ctx, 'ожидался чанк или набор чанков', 'a chunk or a set of chunks was expected')
    for index, item in enumerate(items, 1):
        if not is_chunk(item):
            return kit.fail(ctx, f'элемент №{index} — не чанк', f'item #{index} is not a chunk')
    if not in_range(len(items), bounds['min'], bounds['max']):
        return kit.fail(ctx, f'вложений {len(items)}, нужно от {bounds["min"]} до {bounds["max"]}',
                        f'{len(items)} attachments, from {bounds["min"]} to {bounds["max"]} are needed')
    values = kit.over_values(items, inner, 'вложение', 'attachment', ctx)
    return (yield from kit.quantify(values, inner, kit.EACH, 0, ctx, _ATTACHMENTS))


SPECS = (msg_has_chunks, msg_has_text_chunks, msg_has_binary_chunks, msg_chunk_count_in_range, msg_author_is,
         msg_text_equals, msg_timestamp_after, msg_timestamp_before, msg_timestamp_equals, msg_younger_than,
         msg_older_than, msg_has_meta_key, msg_meta_value_matches, msg_meta_equals, msg_each_chunk,
         msg_at_least_n_chunks, msg_at_most_n_chunks, msg_meta_asserts, msg_has_content, msg_has_text_content,
         msg_has_binary_content, msg_has_text_chunk_containing, msg_flattened_text_contains, msg_has_chunk_with_hint,
         msg_has_binary_chunk_with_magic, msg_each_binary_chunk_with_magic, msg_at_least_n_binary_chunks_with_magic,
         msg_at_most_n_binary_chunks_with_magic, msg_total_text_length_in_range, msg_total_token_count_in_range,
         msg_total_binary_bytes_in_range, msg_total_bytes_in_range, msg_chunk_hints_only_from,
         chunk_is_empty, chunk_is_text_with_length_in_range, chunk_is_binary_with_size_in_range, chunk_has_magic,
         chunk_equals_text, chunk_equals_bytes, chunk_size_in_range, chunk_token_count_in_range, chunk_text_asserts,
         chunk_binary_asserts, chunk_content_asserts, chunk_hint_asserts, chunk_meta_asserts, chunk_has_magic_or_hint, chunk_each_asserts)
