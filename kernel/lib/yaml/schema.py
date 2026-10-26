# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схемы YAML (спека 1.2.2 гл. 10 и репозиторий типов YAML 1.1): какой тег получает простой скаляр без тега и как
текст скаляра становится значением.

`Schema` — база; наследники: `CoreSchema` (1.2, по умолчанию), `JsonSchema` (1.2 «JSON»), `FailsafeSchema` (всё —
строки), `Yaml11Schema` (`yes`/`no`/`on`/`off`, `0777`, `1:30`, даты), `StrictSchema` (профиль строгого YAML ядра:
типы — только явные узкие формы). Новый профиль — новый наследник, без правок сканера и парсера.
"""

__all__ = ('Schema', 'CoreSchema', 'JsonSchema', 'FailsafeSchema', 'Yaml11Schema', 'StrictSchema', 'SCHEMAS',
           'get_schema', 'STR', 'INT', 'FLOAT', 'BOOL', 'NULL', 'SEQ', 'MAP', 'MERGE', 'BINARY', 'TIMESTAMP', 'SET',
           'OMAP', 'PAIRS', 'VALUE', 'parse_timestamp')

import datetime
import re

from kernel.lib.yaml.parser import CORE_PREFIX

STR = CORE_PREFIX + 'str'
INT = CORE_PREFIX + 'int'
FLOAT = CORE_PREFIX + 'float'
BOOL = CORE_PREFIX + 'bool'
NULL = CORE_PREFIX + 'null'
SEQ = CORE_PREFIX + 'seq'
MAP = CORE_PREFIX + 'map'
MERGE = CORE_PREFIX + 'merge'
BINARY = CORE_PREFIX + 'binary'
TIMESTAMP = CORE_PREFIX + 'timestamp'
SET = CORE_PREFIX + 'set'
OMAP = CORE_PREFIX + 'omap'
PAIRS = CORE_PREFIX + 'pairs'
VALUE = CORE_PREFIX + 'value'

_INF = float('inf')
_NAN = float('nan')

_TIMESTAMP = re.compile(
    r'(?P<year>[0-9]{4})-(?P<month>[0-9]{1,2})-(?P<day>[0-9]{1,2})'
    r'(?:(?:[Tt]|[ \t]+)(?P<hour>[0-9]{1,2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})'
    r'(?:\.(?P<fraction>[0-9]*))?'
    r'(?:[ \t]*(?P<tz>Z|(?P<tz_sign>[-+])(?P<tz_hour>[0-9]{1,2})(?::(?P<tz_minute>[0-9]{2}))?))?)?')


def parse_timestamp(text):
    """`!!timestamp` (репозиторий типов 1.1): дата → `date`, дата и время → `datetime` (с поясом — осведомлённый)."""
    found = _TIMESTAMP.fullmatch(text)
    if found is None:
        raise ValueError(f'«{text}» — не метка времени YAML')
    year, month, day = int(found['year']), int(found['month']), int(found['day'])
    if found['hour'] is None:
        return datetime.date(year, month, day)
    fraction = (found['fraction'] or '')[:6].ljust(6, '0')
    zone = None
    if found['tz'] == 'Z':
        zone = datetime.timezone.utc
    elif found['tz']:
        delta = datetime.timedelta(hours=int(found['tz_hour']), minutes=int(found['tz_minute'] or 0))
        zone = datetime.timezone(-delta if found['tz_sign'] == '-' else delta)
    return datetime.datetime(year, month, day, int(found['hour']), int(found['minute']), int(found['second']),
                             int(fraction), tzinfo=zone)


class Schema:
    """Разрешение тегов простых скаляров (`resolve`) и построение скалярных значений по тегу (`scalar`).

    `merge` — понимает ли схема ключ слияния `<<`; `types` — теги скаляров, которые схема строит сама (прочие
    теги ядерного префикса строит конструктор: `!!binary`, `!!timestamp`; незнакомые — `Tagged`)."""

    name = None
    merge = False
    #: Явные теги, которые схема знает: незнакомый явный тег — значение-обёртка `Tagged`.
    types = (STR, SEQ, MAP)
    #: Пустой простой скаляр (`key:` без значения).
    empty = STR

    def resolve(self, text):
        """Тег простого скаляра без явного тега."""
        return STR

    def scalar(self, tag, text):
        """Значение скаляра с тегом `tag` из `types`; текст не той формы — `ValueError` с причиной."""
        if tag == STR:
            return text
        raise ValueError(f'тег {tag} не скалярный в схеме {self.name}')

    def write_scalar(self, value):
        """Текст простого скаляра для значения не-строки (`None`, `bool`, `int`, `float`) — читается этой же
        схемой обратно в то же значение; не выражается — `None`."""
        return None

    def knows(self, tag):
        return tag in self.types


class FailsafeSchema(Schema):
    """§10.1: отображения, списки, строки — больше ничего."""

    name = 'failsafe'


class _Patterns:
    """Таблица разрешения: (тег, скомпилированный шаблон) по порядку; первый подошедший целиком — тег."""

    def __init__(self, pairs):
        self.pairs = tuple(pairs)

    def resolve(self, text, default):
        for tag, pattern in self.pairs:
            if pattern.fullmatch(text):
                return tag
        return default


class CoreSchema(Schema):
    """§10.3: ядерная схема YAML 1.2 — по умолчанию. `yes`, `on`, `0777` (это 777), `1:30`, даты — не угадываются."""

    name = 'core'
    merge = True
    types = (STR, INT, FLOAT, BOOL, NULL, SEQ, MAP, MERGE, BINARY, TIMESTAMP, SET, OMAP, PAIRS)
    empty = NULL
    _patterns = _Patterns((
        (NULL, re.compile(r'~|null|Null|NULL|')),
        (BOOL, re.compile(r'true|True|TRUE|false|False|FALSE')),
        (INT, re.compile(r'[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+')),
        (FLOAT, re.compile(r'[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?'
                           r'|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)')),
        (MERGE, re.compile(r'<<')),
    ))

    def resolve(self, text):
        return self._patterns.resolve(text, STR)

    def scalar(self, tag, text):
        if tag == STR:
            return text
        if tag == NULL:
            if text and self._patterns.resolve(text, STR) != NULL:   # пусто — null в любой схеме с null
                raise ValueError(f'«{text}» — не null')
            return None
        if tag == BOOL:
            if text in ('true', 'True', 'TRUE'):
                return True
            if text in ('false', 'False', 'FALSE'):
                return False
            raise ValueError(f'«{text}» — не булево')
        if tag == INT:
            return self._int(text)
        if tag == FLOAT:
            return self._float(text)
        raise ValueError(f'тег {tag} не скалярный в схеме {self.name}')

    def _int(self, text):
        if re.fullmatch(r'[-+]?[0-9]+', text):
            return int(text)
        if re.fullmatch(r'0o[0-7]+', text):
            return int(text[2:], 8)
        if re.fullmatch(r'0x[0-9a-fA-F]+', text):
            return int(text[2:], 16)
        raise ValueError(f'«{text}» — не целое')

    def _float(self, text):
        lowered = text.lower()
        if lowered in ('.inf', '+.inf'):
            return _INF
        if lowered == '-.inf':
            return -_INF
        if lowered == '.nan':
            return _NAN
        if re.fullmatch(r'[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?', text):
            return float(text)
        raise ValueError(f'«{text}» — не дробное')

    def write_scalar(self, value):
        if value is None:
            return 'null'
        if value is True:
            return 'true'
        if value is False:
            return 'false'
        if isinstance(value, int):
            return str(int(value))
        if isinstance(value, float):
            if value != value:
                return '.nan'
            if value in (_INF, -_INF):
                return '.inf' if value > 0 else '-.inf'
            return repr(float(value))
        return None


class JsonSchema(CoreSchema):
    """§10.2: JSON-схема — простой скаляр только `null`, `true`/`false`, числа JSON; прочий простой — ошибка."""

    name = 'json'
    merge = False
    types = (STR, INT, FLOAT, BOOL, NULL, SEQ, MAP)
    _patterns = _Patterns((
        (NULL, re.compile(r'null')),
        (BOOL, re.compile(r'true|false')),
        (INT, re.compile(r'-?(?:0|[1-9][0-9]*)')),
        (FLOAT, re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]*)?(?:[eE][-+]?[0-9]+)?')),
    ))

    def resolve(self, text):
        tag = self._patterns.resolve(text, None)
        if tag is None:
            raise ValueError(f'простой скаляр «{text}» в JSON-схеме — только null, true, false и числа')
        return tag

    def write_scalar(self, value):
        if isinstance(value, float) and (value != value or value in (_INF, -_INF)):
            return None
        return super().write_scalar(value)


class Yaml11Schema(CoreSchema):
    """Репозиторий типов YAML 1.1 — для старых конфигов (`%YAML 1.1` или явный параметр): `yes`/`no`/`on`/`off`/
    `y`/`n` — булевы, `0777` — восьмеричное, `0b101`, `1_000`, `1:30` (шестидесятеричное), даты — `!!timestamp`."""

    name = 'yaml11'
    _patterns = _Patterns((
        (NULL, re.compile(r'~|null|Null|NULL|')),
        (BOOL, re.compile(r'y|Y|yes|Yes|YES|n|N|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF')),
        (INT, re.compile(r'[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+'
              r'|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+')),
        (FLOAT, re.compile(r'[-+]?[0-9][0-9_]*\.[0-9_]*(?:[eE][-+][0-9]+)?|[-+]?\.[0-9_]+(?:[eE][-+][0-9]+)?'
                r'|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)')),
        (MERGE, re.compile(r'<<')),
        (TIMESTAMP, _TIMESTAMP),
    ))
    _TRUE = frozenset(('y', 'Y', 'yes', 'Yes', 'YES', 'true', 'True', 'TRUE', 'on', 'On', 'ON'))
    _FALSE = frozenset(('n', 'N', 'no', 'No', 'NO', 'false', 'False', 'FALSE', 'off', 'Off', 'OFF'))

    def scalar(self, tag, text):
        if tag == BOOL:
            if text in self._TRUE:
                return True
            if text in self._FALSE:
                return False
            raise ValueError(f'«{text}» — не булево')
        return super().scalar(tag, text)

    @staticmethod
    def _sexagesimal(text, convert):
        sign = -1 if text.startswith('-') else 1
        total = 0
        for part in text.lstrip('+-').split(':'):
            total = total * 60 + convert(part)
        return sign * total

    def _int(self, text):
        if self._patterns.resolve(text, None) != INT and not re.fullmatch(r'[-+]?[0-9_]+', text):
            raise ValueError(f'«{text}» — не целое')
        body = text.replace('_', '')
        if ':' in body:
            return self._sexagesimal(body, int)
        sign = -1 if body.startswith('-') else 1
        digits = body.lstrip('+-')
        if digits.startswith('0b'):
            return sign * int(digits[2:], 2)
        if digits.startswith('0x'):
            return sign * int(digits[2:], 16)
        if len(digits) > 1 and digits.startswith('0'):
            return sign * int(digits, 8)
        return sign * int(digits)

    def _float(self, text):
        lowered = text.lower()
        if lowered in ('.inf', '+.inf', '-.inf', '.nan'):
            return super()._float(text)
        if self._patterns.resolve(text, None) not in (FLOAT, INT):
            raise ValueError(f'«{text}» — не дробное')
        body = text.replace('_', '')
        if ':' in body:
            return float(self._sexagesimal(body, float))
        return float(body)

    def write_scalar(self, value):
        text = super().write_scalar(value)
        if isinstance(value, float) and text is not None and 'e' in text and '.' not in text:
            mantissa, exponent = text.split('e')
            text = f'{mantissa}.0e{exponent if exponent[0] in "+-" else "+" + exponent}'
        return text


class StrictSchema(Schema):
    """Профиль строгого YAML ядра (ТЗ «полный YAML в ядре» §8): типы — только явные узкие формы `12`, `-3`, `1.5`,
    `true`, `false`; всё прочее — строки (`yes`, `null`, `~`, даты, `1e3`, `.inf`, `0x1F`, `0777`, `1:30`, `+12`); пустое —
    пустая строка. Ключа слияния нет (ссылок в профиле нет)."""

    name = 'strict'
    types = (STR, INT, FLOAT, BOOL)
    # Ведущий ноль — часть значения (права файлов `0644`, идентификаторы `007`): такие формы — строки (ответ головной
    # сессии 26.10; прежний строгий YAML читал их целыми — совместимость не довод, слово архитектора 26.10).
    _INT = re.compile(r'-?(?:0|[1-9][0-9]*)')
    _FLOAT = re.compile(r'-?(?:0|[1-9][0-9]*)\.[0-9]+')

    def resolve(self, text):
        if text in ('true', 'false'):
            return BOOL
        if self._INT.fullmatch(text):
            return INT
        if self._FLOAT.fullmatch(text):
            return FLOAT
        return STR

    def scalar(self, tag, text):
        if tag == STR:
            return text
        if tag == BOOL:
            return text == 'true'
        if tag == INT:
            return int(text)
        if tag == FLOAT:
            return float(text)
        raise ValueError(f'тег {tag} не скалярный в схеме {self.name}')


SCHEMAS = {schema.name: schema for schema in (CoreSchema(), JsonSchema(), FailsafeSchema(), Yaml11Schema(),
                                              StrictSchema())}


def get_schema(schema):
    """Схема по имени (`core`, `json`, `failsafe`, `yaml11`, `strict`) или экземпляр `Schema` как есть."""
    if isinstance(schema, Schema):
        return schema
    if schema not in SCHEMAS:
        raise ValueError(f'схема YAML {schema!r} неизвестна: {", ".join(sorted(SCHEMAS))}')
    return SCHEMAS[schema]
