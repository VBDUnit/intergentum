# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема параметров эффектора и структур анализаторов и генераторов (ТЗ 1.11г §1 п.3, п.5–6; записка §4.2).

Структура — всегда словарь: ключи — строки по конвенции (латиница в нижнем регистре, цифры, `_`, не с цифры),
значения — `None`, bool, int, float, str, bytes, список (кортеж), словарь; циклов нет; потолки размера (сумма байт
строк и байтовых значений) и глубины. Одиночный результат — ключ `value`.

`Schema` — упорядоченный набор полей `Field` (имя, вид, умолчание). Проверка по схеме двух сортов:
- лояльная (`coerce`) — для входа генератора и параметров эффектора: float принимает int и Decimal, int — float с целым
  значением, bytes — bytearray и memoryview, список — кортеж; bool числом не считается, строка в число не
  превращается; лишние ключи входа игнорируются (у параметров — ошибка: опечатка не должна пропасть молча);
- строгая (`check`) — для выхода анализатора: паспорт не должен врать (float принимает int, иначе — точный вид).

Модуль ядра не импортирует: им пользуется и сторона воркера без ядра. Схема утверждений движка правил не подходит:
у неё виды-узлы и шаблоны, а движок правил сам пользуется менеджером мультимодальности (обратная зависимость — кольцо).
"""
import dataclasses
from decimal import Decimal
from fractions import Fraction

from kernel.multimodal.errors import StructureError

__all__ = ('REQUIRED', 'KINDS', 'Field', 'Schema', 'check_structure', 'check_key')


class _Required:
    __slots__ = ()

    def __repr__(self):
        return 'REQUIRED'


#: Маркер «умолчания нет — поле обязательно».
REQUIRED = _Required()
KINDS = ('any', 'none', 'bool', 'int', 'float', 'str', 'bytes', 'list', 'dict')
_SCALARS = (type(None), bool, int, float, str, bytes)


def check_key(key, where='структура'):
    """Ключ структуры по конвенции: латиница в нижнем регистре, цифры, `_`, не с цифры."""
    if (not isinstance(key, str) or not key or not key.isascii() or key[0].isdigit()
            or not all(char.islower() or char.isdigit() or char == '_' for char in key)):
        raise StructureError(f'{where}: ключ {key!r} не по конвенции — латиница в нижнем регистре, цифры и «_», '
                             f'не с цифры')
    return key


def check_structure(value, *, max_bytes, max_depth):
    """Проверить структуру: словарь по правилам, без циклов, в потолках; вернуть её же."""
    if not isinstance(value, dict):
        raise StructureError(f'структура — всегда словарь, получено {type(value).__name__}')
    budget = [max_bytes]
    _walk(value, 'структура', 1, max_depth, budget, set())
    return value


def _walk(value, path, depth, max_depth, budget, active):
    # Байты — только неизменяемые `bytes`, как в строгом поле схемы (ТЗ 1.15ж, пакет 4.13: MM-12.3): `bytearray`
    # падает в «вне набора структуры» ниже.
    if isinstance(value, (str, bytes)):
        budget[0] -= len(value.encode('utf-8')) if isinstance(value, str) else len(value)
        if budget[0] < 0:
            raise StructureError(f'{path}: структура больше потолка размера — бинарщине место в чанке')
        return
    if isinstance(value, _SCALARS):
        return
    if not isinstance(value, (list, tuple, dict)):
        raise StructureError(f'{path}: значение {type(value).__name__} вне набора структуры (None, bool, int, float, '
                             f'str, bytes, список, словарь)')
    if depth > max_depth:
        raise StructureError(f'{path}: структура глубже потолка {max_depth}')
    if id(value) in active:
        raise StructureError(f'{path}: цикл — контейнер вложен сам в себя')
    active.add(id(value))
    try:
        if isinstance(value, dict):
            for key, item in value.items():
                check_key(key, path)
                _walk(item, f'{path}.{key}', depth + 1, max_depth, budget, active)
        else:
            for index, item in enumerate(value):
                _walk(item, f'{path}[{index}]', depth + 1, max_depth, budget, active)
    finally:
        active.discard(id(value))


def _number(value):
    return isinstance(value, (int, float, Decimal, Fraction)) and not isinstance(value, bool)


def _coerce(kind, value, where):
    """Лояльное приведение значения к виду; неприводимое — `StructureError`."""
    if kind == 'any':
        return value
    if kind == 'none' and value is None:
        return None
    if kind == 'bool' and isinstance(value, bool):
        return value
    if kind == 'str' and isinstance(value, str):
        return value
    if kind == 'float' and _number(value):
        return float(value)
    if kind == 'int' and _number(value):
        if isinstance(value, int):
            return value
        try:
            if value == int(value):
                return int(value)
        except (ValueError, OverflowError):
            pass                                # NaN и бесконечность целыми не бывают
    if kind == 'bytes' and isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if kind == 'list' and isinstance(value, (list, tuple)):
        return list(value)
    if kind == 'dict' and isinstance(value, dict):
        return value
    raise StructureError(f'{where}: ожидается {kind}, получено {type(value).__name__} {value!r:.60}')


def _strict(kind, value, where):
    """Строгая проверка вида: точный тип (float принимает int, bool числом не считается)."""
    ok = {'any': True, 'none': value is None, 'bool': isinstance(value, bool), 'str': isinstance(value, str),
          'int': isinstance(value, int) and not isinstance(value, bool),
          'float': isinstance(value, (int, float)) and not isinstance(value, bool),
          'bytes': isinstance(value, bytes), 'list': isinstance(value, (list, tuple)),
          'dict': isinstance(value, dict)}[kind]
    if not ok:
        raise StructureError(f'{where}: ожидается {kind}, получено {type(value).__name__} {value!r:.60}')


@dataclasses.dataclass(frozen=True, slots=True)
class Field:
    """Поле схемы: имя (ключ по конвенции), вид, умолчание (`REQUIRED` — обязательно), описание, единица."""

    name: str
    kind: str = 'any'
    default: object = REQUIRED
    description: str = ''
    unit: str = ''

    def __post_init__(self):
        check_key(self.name, 'поле схемы')
        if self.kind not in KINDS:
            raise StructureError(f'поле «{self.name}»: вид {self.kind!r} вне набора {KINDS}')
        if self.default is not REQUIRED:
            _coerce(self.kind, self.default, f'умолчание поля «{self.name}»')

    @property
    def required(self):
        return self.default is REQUIRED

    def missing_value(self):
        return self.default


class Schema:
    """Упорядоченный неизменяемый набор полей."""

    __slots__ = ('_fields', '_by_name')

    def __init__(self, fields=()):
        if isinstance(fields, Schema):
            fields = fields.fields
        if not isinstance(fields, (tuple, list)) or not all(isinstance(field, Field) for field in fields):
            raise StructureError('схема — кортеж полей Field')
        by_name = {}
        for field in fields:
            if field.name in by_name:
                raise StructureError(f'поле «{field.name}» в схеме дважды')
            by_name[field.name] = field
        self._fields = tuple(fields)
        self._by_name = by_name

    @property
    def fields(self):
        return self._fields

    @property
    def names(self):
        return tuple(self._by_name)

    def get(self, name):
        return self._by_name.get(name)

    def __len__(self):
        return len(self._fields)

    def __iter__(self):
        return iter(self._fields)

    def __repr__(self):
        return f'Schema({", ".join(f"{field.name}:{field.kind}" for field in self._fields)})'

    def coerce(self, mapping, *, unknown_is_error=False, where='структура'):
        """Лояльно привести словарь к схеме: умолчания подставлены, лишние ключи — игнор (или ошибка)."""
        if not isinstance(mapping, dict):
            raise StructureError(f'{where}: ожидается словарь, получено {type(mapping).__name__}')
        if unknown_is_error:
            unknown = sorted(set(mapping) - set(self._by_name), key=str)
            if unknown:
                raise StructureError(f'{where}: неизвестные ключи {unknown}; есть {list(self._by_name)}')
        out = {}
        for field in self._fields:
            if field.name in mapping:
                out[field.name] = _coerce(field.kind, mapping[field.name], f'{where}.{field.name}')
            elif field.required:
                raise StructureError(f'{where}: нет обязательного ключа «{field.name}»')
            else:
                out[field.name] = field.missing_value()
        return out

    def check(self, mapping, where='структура'):
        """Строго сверить словарь со схемой: обязательные есть, виды точные; лишние ключи допустимы."""
        if not isinstance(mapping, dict):
            raise StructureError(f'{where}: ожидается словарь, получено {type(mapping).__name__}')
        for field in self._fields:
            if field.name in mapping:
                _strict(field.kind, mapping[field.name], f'{where}.{field.name}')
            elif field.required:
                raise StructureError(f'{where}: нет обязательного ключа «{field.name}»')
        return mapping
