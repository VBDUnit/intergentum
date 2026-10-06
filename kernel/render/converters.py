# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Значения мира данных → текст (концепт 040 «Защищённая функция генерации текста»; ТЗ 1.12 §1 п.12).

Умолчания по канону: строка — как есть, числа — текстом, байты — плашкой `[N байт]`, коллекции — плашкой
`[тип N элементов]` (содержимое коллекции в текст не приводится — для этого `{{#each}}`). Булево — словом на языке
опций. Преобразователи вызывающего затеняют и дополняют умолчания; тип ищется точно, затем по цепочке предков —
`bool` подкласс `int`, и наивный `isinstance(v, int)` превратил бы `True` в `1`.
"""
import decimal

from kernel.render.errors import RenderValueTypeError

_BOOL = {'ru': ('да', 'нет'), 'en': ('yes', 'no')}
_BYTES = {'ru': 'байт', 'en': 'bytes'}
_ITEMS = {'ru': 'элементов', 'en': 'items'}
_COLLECTIONS = {'ru': {list: 'список', tuple: 'кортеж', dict: 'словарь', set: 'множество', frozenset: 'множество'},
                'en': {list: 'list', tuple: 'tuple', dict: 'dict', set: 'set', frozenset: 'set'}}


def _lang(language):
    return language if language in _BOOL else 'en'


def default_converter(cls, language):
    """Преобразователь по умолчанию для класса `cls` или `None`."""
    language = _lang(language)
    if cls is bool:
        yes, no = _BOOL[language]
        return lambda value: yes if value else no
    if cls is str:
        return lambda value: value
    if cls in (int, float, decimal.Decimal):
        return str
    if cls in (bytes, bytearray):
        return lambda value: f'[{len(value)} {_BYTES[language]}]'
    if cls is memoryview:
        return lambda value: f'[{value.nbytes} {_BYTES[language]}]'
    name = _COLLECTIONS[language].get(cls)
    if name is not None:
        return lambda value: f'[{name} {len(value)} {_ITEMS[language]}]'
    return None


def default_fallback(value):
    """Запасной преобразователь по умолчанию: `None` — `<NONE>`, иной тип — ошибка."""
    if value is None:
        return '<NONE>'
    raise RenderValueTypeError(f'тип {type(value).__name__} не поддерживается рендером: передай его преобразователь '
                               f'в опции converters или fallback_converter')


def to_text(value, converters, fallback, language):
    """Текст значения: по `type(value).__mro__` — сначала преобразователь вызывающего, затем умолчание."""
    for cls in type(value).__mro__:
        if converters is not None and cls in converters:
            converter = converters[cls]
            break
        converter = default_converter(cls, language)
        if converter is not None:
            break
    else:
        converter = fallback if fallback is not None else default_fallback
    text = converter(value)
    if not isinstance(text, str):
        raise RenderValueTypeError(f'преобразователь значения типа {type(value).__name__} вернул '
                                   f'{type(text).__name__}, а не строку')
    return text
