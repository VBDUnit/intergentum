# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Основа встроенных утверждений: спецификация, обёртки листа и составного, прозы (каталог 042_builtin;
записка §8).

Встроенное утверждение — функция плюс спецификация. Обёртка `leaf` превращает возврат функции в результат узла:
`True` — пройдено; `False` — провал, причина строится из прозы утверждения и аргумента («'abc': не выполнено —
начинается с «/home»»); `Why(ru, en)` — провал с собственной причиной (например, «ожидалась строка»). При
нулевой глубине причин ничего не строится. Обёртка `composite` делает тело генератором, который получает `ctx`
и ручки вложенных. Прозы — шаблоны `str.format` над параметрами узла (вложенные — уже фразами), с готовыми
хвостами про регистр и «е/ё».
"""
import dataclasses
import inspect

from kernel.entities.chunks import BinaryChunk, Chunk, TextChunk
from kernel.entities.message import Message
from kernel.rules import reasons
from kernel.rules.schema import REQUIRED, AssertionParameter, is_number, prose_value

__all__ = ('BuiltinSpec', 'Why', 'P', 'CS', 'leaf', 'composite', 'is_str', 'is_num', 'is_msg', 'is_chunk',
           'is_text_chunk', 'is_binary_chunk', 'expect', 'fold', 'same', 'in_range')


@dataclasses.dataclass(frozen=True, slots=True)
class BuiltinSpec:
    """Спецификация встроенного: всё, что уходит в `kernel_register_assertion_atomic` от имени ядра."""

    name: str
    body: object
    schema: tuple
    sync_allowed: bool
    description: str
    prose: dict
    can_run_sync: object = None
    body_async: object = None
    awaits: bool = False


class Why:
    """Собственная причина провала листа на двух языках (выбирается по языку проверки)."""

    __slots__ = ('ru', 'en')

    def __init__(self, ru, en):
        self.ru = ru
        self.en = en


def P(name, kind='value', default=REQUIRED, choices=()):
    return AssertionParameter(name, kind, default, tuple(choices))


#: «Регистр [не]важен» — параметр, умолчание «важен» (каталог §0).
CS = P('case_sensitive', 'bool', True)


def _prose_params(params, language):
    out = {}
    for key, value in params.items():
        out[key] = prose_value(value) if isinstance(value, (tuple, list, frozenset)) else value
    if params.get('case_sensitive') is False:
        out['_cs'] = ' (без учёта регистра)' if language == 'ru' else ' (case-insensitive)'
    else:
        out['_cs'] = ''
    if params.get('yo_equals_ye') is True:
        out['_yo'] = ', «е» и «ё» равны' if language == 'ru' else ', «е» equals «ё»'
    else:
        out['_yo'] = ''
    return out


def proses(ru, en):
    """Проза встроенного: словарь «язык → вызываемое params → фраза» из двух шаблонов (концепт 042)."""
    return {'ru': prose_function(ru, 'ru'), 'en': prose_function(en, 'en')}


def prose_function(template, language):
    if callable(template):
        return template

    def prose(params):
        return template.format(**_prose_params(params, language))
    return prose


def leaf(name, schema, ru, en, description=None, sync=True):
    """Декоратор листа: функция `(argument, **params) → True | False | Why` → спецификация встроенного."""
    prose = proses(ru, en)

    def decorate(function):
        wants_ctx = 'ctx' in inspect.signature(function).parameters

        def body(argument, ctx, **params):
            result = function(argument, ctx=ctx, **params) if wants_ctx else function(argument, **params)
            if result is True:
                return True
            if not ctx.wants_reason:
                return False
            if isinstance(result, Why):
                return ctx.text(result.ru, result.en)
            text = prose.get(ctx.language, prose['en'])(params)
            return reasons.unmet(ctx, argument, text)
        body.__name__ = body.__qualname__ = 'builtin_' + name.replace('.', '_')
        return BuiltinSpec(name, body, tuple(schema), sync, description or _describe(ru), prose)
    return decorate


def composite(name, schema, ru, en, description=None, sync=True, awaits=False):
    """Декоратор составного: генератор `(argument, ctx, **params)` → спецификация встроенного."""
    prose = proses(ru, en)

    def decorate(function):
        def body(argument, ctx, **params):
            return (yield from function(argument, ctx, **params))
        body.__name__ = body.__qualname__ = 'builtin_' + name.replace('.', '_')
        return BuiltinSpec(name, body, tuple(schema), sync, description or _describe(ru), prose,
                           awaits=awaits)
    return decorate


def _describe(template):
    return template if isinstance(template, str) else 'встроенное утверждение'


# --- типы аргументов ---

def is_str(value):
    return isinstance(value, str)


def is_num(value):
    return is_number(value)


def is_msg(value):
    return isinstance(value, Message)


def is_chunk(value):
    return isinstance(value, Chunk)


def is_text_chunk(value):
    return isinstance(value, TextChunk)


def is_binary_chunk(value):
    return isinstance(value, BinaryChunk)


_EXPECTED = {
    'str': ('ожидалась строка', 'a string was expected'),
    'num': ('ожидалось число', 'a number was expected'),
    'msg': ('ожидалось сообщение', 'a message was expected'),
    'chunk': ('ожидался чанк', 'a chunk was expected'),
    'text_chunk': ('ожидался текстовый чанк', 'a text chunk was expected'),
    'binary_chunk': ('ожидался бинарный чанк', 'a binary chunk was expected'),
    'bytes': ('ожидались байты', 'bytes were expected'),
    'list': ('ожидался список', 'a list was expected'),
    'dict': ('ожидался словарь', 'a dictionary was expected'),
    'datetime': ('ожидалась дата-время', 'a datetime was expected'),
}


def expect(kind, value):
    """Причина «не тот тип аргумента»."""
    ru, en = _EXPECTED[kind]
    shown = reasons.short_repr(value, 60)
    return Why(f'{ru}, получено {type(value).__name__} {shown}', f'{en}, got {type(value).__name__} {shown}')


def fold(text, case_sensitive, yo_equals_ye=False):
    """Строка к виду сравнения: без учёта регистра — casefold; «е=ё» — ё→е."""
    if not case_sensitive:
        text = text.casefold()
    if yo_equals_ye:
        text = text.replace('ё', 'е').replace('Ё', 'Е')
    return text


def same(left, right, case_sensitive=True):
    """Равенство значений набора Value: bool отличим от чисел; числа — по значению; строки — с регистром/без."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if is_number(left) and is_number(right):
        try:
            return left == right
        except (TypeError, ValueError):
            return False
    if isinstance(left, str) and isinstance(right, str):
        return fold(left, case_sensitive) == fold(right, case_sensitive)
    if type(left) is not type(right) and not (isinstance(left, (list, tuple)) and isinstance(right, (list, tuple))):
        return False
    try:
        return left == right
    except (TypeError, ValueError):
        return False


def in_range(value, low, high):
    """Включительный диапазон; NaN не попадает никуда; несравнимое — не попадает."""
    try:
        return low <= value <= high
    except (TypeError, ValueError, ArithmeticError):
        return False
