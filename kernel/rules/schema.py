# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема аргументов утверждения и живые шаблоны `{{global.*}}` (концепт 042 «Аргументы утверждения»,
«Глобальные переменные»; арх 042 §1, §4, §6; записка §2.2–§2.3).

`AssertionParameter` — имя, вид, умолчание, варианты выбора. `AssertionSchema` — упорядоченный набор параметров;
проверяется при регистрации (гейт), параметры узла приводятся к каноническому виду при загрузке дерева.
Виды-узлы (`assertion`, `assertions`, `assertion_ref`) разбирает парсер, остальные — `convert`.

`LiveTemplate` — строковый параметр (или список), где найден `{{global.имя}}`: помечается ОДИН раз при загрузке,
резолвится при каждой проверке. Ищется простым сканером без регулярных выражений.
"""
import dataclasses
import datetime
from decimal import Decimal
from fractions import Fraction

from kernel.rules.errors import AssertionRegistrationError


class _Required:
    __slots__ = ()

    def __repr__(self):
        return 'REQUIRED'


#: Маркер «умолчания нет — параметр обязателен».
REQUIRED = _Required()

NODE = 'assertion'
NODES = 'assertions'
NODE_REF = 'assertion_ref'
NODE_KINDS = frozenset((NODE, NODES, NODE_REF))
VALUE_KINDS = frozenset(('value', 'str', 'int', 'number', 'bool', 'bytes', 'datetime', 'timedelta', 'choice',
                         'str_list', 'value_list', 'bytes_list', 'str_pairs', 'weekdays'))
KINDS = NODE_KINDS | VALUE_KINDS

_WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
_TEMPLATE_OPEN = '{{global.'
_TEMPLATE_CLOSE = '}}'


class ParameterValueError(ValueError):
    """Значение параметра не подходит его виду (стадия «параметры» при загрузке, ошибка — при подстановке)."""


@dataclasses.dataclass(frozen=True, slots=True)
class AssertionParameter:
    """Параметр утверждения: имя (ключ в файле дерева), вид, умолчание, варианты для вида `choice`."""

    name: str
    kind: str = 'value'
    default: object = REQUIRED
    choices: tuple = ()

    @property
    def required(self):
        return self.default is REQUIRED

    @property
    def is_node(self):
        return self.kind in NODE_KINDS


class AssertionSchema:
    """Проверенный упорядоченный набор параметров; неизменяем."""

    __slots__ = ('_parameters', '_by_name')

    def __init__(self, parameters=()):
        if isinstance(parameters, AssertionSchema):
            parameters = parameters.parameters
        if not isinstance(parameters, (tuple, list)):
            raise AssertionRegistrationError(f'схема — кортеж AssertionParameter, получено {type(parameters).__name__}')
        by_name = {}
        for index, parameter in enumerate(parameters):
            if not isinstance(parameter, AssertionParameter):
                raise AssertionRegistrationError(f'элемент схемы — AssertionParameter, получено '
                                                 f'{type(parameter).__name__}')
            name = parameter.name
            if not isinstance(name, str) or not name.isidentifier() or name == 'assert':
                raise AssertionRegistrationError(f'имя параметра {name!r} — идентификатор (и не «assert»)')
            if name in by_name:
                raise AssertionRegistrationError(f'параметр «{name}» в схеме дважды')
            if name in ('argument', 'ctx'):
                raise AssertionRegistrationError(f'имя параметра «{name}» занято протоколом тела утверждения')
            if parameter.kind not in KINDS:
                raise AssertionRegistrationError(f'параметр «{name}»: вид {parameter.kind!r} вне набора {sorted(KINDS)}')
            if parameter.kind == NODES and index != len(parameters) - 1:
                raise AssertionRegistrationError(f'параметр «{name}»: набор вложенных (assertions) — только последним')
            if parameter.kind == 'choice':
                if (not isinstance(parameter.choices, tuple) or not parameter.choices or
                        not all(isinstance(choice, str) for choice in parameter.choices)):
                    raise AssertionRegistrationError(f'параметр «{name}»: вид choice требует кортеж строк choices')
            elif parameter.choices:
                raise AssertionRegistrationError(f'параметр «{name}»: choices только у вида choice')
            if not parameter.required:
                if parameter.is_node:
                    raise AssertionRegistrationError(f'параметр-узел «{name}»: умолчаний у вложенных нет')
                try:
                    convert(parameter, parameter.default)
                except ParameterValueError as error:
                    raise AssertionRegistrationError(f'параметр «{name}»: умолчание не подходит виду: {error}') from None
            by_name[name] = parameter
        self._parameters = tuple(parameters)
        self._by_name = by_name

    @property
    def parameters(self):
        return self._parameters

    @property
    def names(self):
        return tuple(self._by_name)

    def get(self, name):
        return self._by_name.get(name)

    @property
    def has_nested(self):
        return any(parameter.kind in (NODE, NODES) for parameter in self._parameters)

    def __iter__(self):
        return iter(self._parameters)

    def __len__(self):
        return len(self._parameters)

    def __repr__(self):
        return f'AssertionSchema({", ".join(f"{p.name}:{p.kind}" for p in self._parameters)})'


# --- приведение значений ---

def _is_number(value):
    return isinstance(value, (int, float, Decimal, Fraction)) and not isinstance(value, bool)


def _hex_bytes(text):
    cleaned = ''.join(text.split()).replace(':', '')
    if cleaned[:2].lower() == '0x':
        cleaned = cleaned[2:]
    if len(cleaned) % 2:
        raise ParameterValueError(f'шестнадцатеричная строка нечётной длины: {text!r}')
    try:
        return bytes.fromhex(cleaned)
    except ValueError:
        raise ParameterValueError(f'не шестнадцатеричная строка: {text!r}') from None


def _to_bytes(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        return _hex_bytes(value)
    if isinstance(value, (list, tuple)):
        if all(isinstance(item, int) and not isinstance(item, bool) and 0 <= item <= 255 for item in value):
            return bytes(value)
    raise ParameterValueError(f'ожидались байты (шестнадцатеричная строка или список чисел 0..255), '
                              f'получено {value!r}')


def _weekday(value):
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 7:
        return value
    if isinstance(value, str) and value.casefold()[:3] in _WEEKDAYS:
        return _WEEKDAYS.index(value.casefold()[:3]) + 1
    raise ParameterValueError(f'день недели — 1..7 (понедельник — 1) или mon..sun, получено {value!r}')


def _plain_value(value):
    """Значение вида `value`: скаляры набора Value и плоские коллекции из них (без узлов)."""
    if value is None or isinstance(value, (bool, str, bytes, datetime.datetime, datetime.date, datetime.timedelta)):
        return value
    if _is_number(value):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_plain_value(item) for item in value)
    if isinstance(value, dict):
        return {key: _plain_value(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return frozenset(_plain_value(item) for item in value)
    raise ParameterValueError(f'значение вида value — скаляр или коллекция, получено {type(value).__name__}')


def convert(parameter, value):
    """Привести значение параметра к каноническому виду или бросить `ParameterValueError`."""
    kind = parameter.kind
    if kind == 'value':
        return _plain_value(value)
    if kind == 'str':
        if not isinstance(value, str):
            raise ParameterValueError(f'ожидалась строка, получено {type(value).__name__}')
        return value
    if kind == 'int':
        if not isinstance(value, int) or isinstance(value, bool):
            raise ParameterValueError(f'ожидалось целое, получено {value!r}')
        return value
    if kind == 'number':
        if not _is_number(value):
            raise ParameterValueError(f'ожидалось число, получено {value!r}')
        return value
    if kind == 'bool':
        if not isinstance(value, bool):
            raise ParameterValueError(f'ожидалось булево, получено {value!r}')
        return value
    if kind == 'bytes':
        return _to_bytes(value)
    if kind == 'datetime':
        if not isinstance(value, datetime.datetime):
            raise ParameterValueError(f'ожидалась дата-время, получено {value!r}')
        return value
    if kind == 'timedelta':
        if not isinstance(value, datetime.timedelta):
            raise ParameterValueError(f'ожидался интервал, получено {value!r}')
        return value
    if kind == 'choice':
        if not isinstance(value, str) or value not in parameter.choices:
            raise ParameterValueError(f'ожидалось одно из {list(parameter.choices)}, получено {value!r}')
        return value
    if not isinstance(value, (list, tuple)):
        raise ParameterValueError(f'ожидался список, получено {type(value).__name__}')
    if kind == 'str_list':
        if not all(isinstance(item, str) for item in value):
            raise ParameterValueError('ожидался список строк')
        return tuple(value)
    if kind == 'value_list':
        return tuple(_plain_value(item) for item in value)
    if kind == 'bytes_list':
        return tuple(_to_bytes(item) for item in value)
    if kind == 'str_pairs':
        pairs = []
        for item in value:
            if (not isinstance(item, (list, tuple)) or len(item) != 2 or
                    not all(isinstance(part, str) for part in item)):
                raise ParameterValueError(f'пара замены — [«что», «на что»], получено {item!r}')
            pairs.append((item[0], item[1]))
        return tuple(pairs)
    if kind == 'weekdays':
        return tuple(_weekday(item) for item in value)
    raise ParameterValueError(f'вид {kind!r} не приводится этим путём')


def serialize(parameter, value):
    """Каноническое значение → структура файла дерева (байты — шестнадцатеричной строкой, кортежи — списками)."""
    kind = parameter.kind
    if kind == 'bytes':
        return value.hex(' ')
    if kind == 'bytes_list':
        return [item.hex(' ') for item in value]
    if kind == 'str_pairs':
        return [[left, right] for left, right in value]
    return _structure(value)


def _structure(value):
    if isinstance(value, tuple):
        return [_structure(item) for item in value]
    if isinstance(value, frozenset):
        return [_structure(item) for item in sorted(value, key=repr)]
    if isinstance(value, dict):
        return {key: _structure(item) for key, item in value.items()}
    if isinstance(value, bytes):
        return value.hex(' ')
    return value


def prose_value(value):
    """Значение параметра → текст для прозы: списки через запятую, байты шестнадцатеричными, строки как есть."""
    if isinstance(value, LiveTemplate):
        return value.text
    if isinstance(value, ArgumentRef):
        return f'<{value.name}>'
    if isinstance(value, bytes):
        return value.hex(' ')
    if isinstance(value, (tuple, list, frozenset, set)):
        return ', '.join(prose_value(item) for item in value)
    if isinstance(value, dict):
        return ', '.join(f'{key}: {prose_value(item)}' for key, item in value.items())
    return str(value)


# --- живые шаблоны ---

def _split_template(text):
    """Строка → кортеж частей: строки-литералы и `(имя,)` плейсхолдеры; `None`, если плейсхолдеров нет."""
    if _TEMPLATE_OPEN not in text:
        return None
    parts = []
    position = 0
    found = False
    while True:
        start = text.find(_TEMPLATE_OPEN, position)
        if start < 0:
            break
        end = text.find(_TEMPLATE_CLOSE, start + len(_TEMPLATE_OPEN))
        if end < 0:
            break
        name = text[start + len(_TEMPLATE_OPEN):end]
        if not name or any(char.isspace() or char in '{}' for char in name):
            parts.append(text[position:start + 1])
            position = start + 1
            continue
        if start > position:
            parts.append(text[position:start])
        parts.append((name,))
        found = True
        position = end + len(_TEMPLATE_CLOSE)
    if not found:
        return None
    if position < len(text):
        parts.append(text[position:])
    return tuple(parts)


class ShownAsTemplate(str):
    """Подставленная строка, которая в тексте причин показывает исходный шаблон (`{{global.x}}`), а в сравнениях
    работает как значение: `format`/`repr` → шаблон, все строковые операции — над значением (вердикт к отчёту 1.9,
    вопрос 13: значение глобальной переменной не утекает в причины и дальше в лог)."""

    def __new__(cls, value, template):
        made = super().__new__(cls, value)
        made.template = template
        return made

    def __format__(self, spec):
        return format(self.template, spec)

    def __repr__(self):
        return repr(self.template)


class ArgumentRef:
    """Ссылка «параметр = другой аргумент» — `{ ref = "имя" }` в файле (вердикт к отчёту 1.9, вопрос 6): значение
    берётся при проверке из корневого аргумента-словаря."""

    __slots__ = ('parameter', 'name')

    def __init__(self, parameter, name):
        self.parameter = parameter
        self.name = name

    def __repr__(self):
        return f'ArgumentRef({self.name!r})'


def find_ref(parameter, value):
    """`{ ref = "имя" }` → `ArgumentRef`; иная таблица с ключом `ref` — ошибка вида; прочее — `None`."""
    if not isinstance(value, dict) or 'ref' not in value:
        return None
    name = value['ref']
    if set(value) != {'ref'} or not isinstance(name, str) or not name:
        raise ParameterValueError(f'ссылка на аргумент — таблица {{ ref = "имя" }} с непустым именем, получено {value!r}')
    return ArgumentRef(parameter, name)


class LiveTemplate:
    """Параметр с `{{global.*}}`: исходный текст и разобранные части; резолвится при каждой проверке."""

    __slots__ = ('parameter', 'raw', '_parts')

    def __init__(self, parameter, raw, parts):
        self.parameter = parameter
        self.raw = raw                  # строка или кортеж элементов списка (строки-шаблоны и прочее)
        self._parts = parts             # для строки — части; для списка — кортеж частей-или-None на элемент

    @property
    def text(self):
        return self.raw if isinstance(self.raw, str) else ', '.join(str(item) for item in self.raw)

    @staticmethod
    def _whole(parts):
        return len(parts) == 1 and isinstance(parts[0], tuple)

    @property
    def has_embedded(self):
        """Есть ли плейсхолдер ВНУТРИ текста (не вся строка целиком) — такой подставляет склейка или рендерер."""
        items = (self._parts,) if isinstance(self.raw, str) else self._parts
        return any(parts and not self._whole(parts) for parts in items)

    @property
    def embedded_texts(self):
        """Тексты с плейсхолдером ВНУТРИ — то, что при полном рендере параметров отдаётся рендереру ядра."""
        if isinstance(self.raw, str):
            return (self.raw,) if self._parts and not self._whole(self._parts) else ()
        return tuple(item for item, parts in zip(self.raw, self._parts) if parts and not self._whole(parts))

    @property
    def names(self):
        items = (self._parts,) if isinstance(self.raw, str) else self._parts
        return tuple(part[0] for parts in items if parts for part in parts if isinstance(part, tuple))

    @classmethod
    def _fill(cls, parts, read, render, text):
        if cls._whole(parts):
            return read(parts[0][0])                    # целиком плейсхолдер — значение как есть, любого типа
        if render is not None:
            return render(text)                         # флаг полного рендера: рендерер ядра (заход 1.12)
        chunks = []
        for part in parts:
            if isinstance(part, str):
                chunks.append(part)
                continue
            value = read(part[0])
            if isinstance(value, str):
                chunks.append(value)
            elif _is_number(value):
                chunks.append(str(value))
            else:
                raise ParameterValueError(f'переменная «{part[0]}» ({type(value).__name__}) не подставляется в текст: '
                                          f'внутри строки — только строки и числа')
        return ''.join(chunks)

    def resolve(self, read, render=None, show_template=False):
        """`read(имя)` → значение переменной (или исключение); `render(текст)` — полный рендер плейсхолдеров внутри
        текста (или `None` — склейка); `show_template` — строки-результаты показывают в причинах шаблон."""
        if isinstance(self.raw, str):
            filled = self._fill(self._parts, read, render, self.raw)
            if show_template and isinstance(filled, str):
                filled = ShownAsTemplate(filled, self.raw)
        else:
            filled = [self._fill(parts, read, render, item) if parts else item
                      for item, parts in zip(self.raw, self._parts)]
            if show_template:
                filled = [ShownAsTemplate(value, item) if parts and isinstance(value, str) else value
                          for value, item, parts in zip(filled, self.raw, self._parts)]
        return convert(self.parameter, filled)

    def __repr__(self):
        return f'LiveTemplate({self.raw!r})'


def find_template(parameter, value):
    """Значение параметра с плейсхолдерами → `LiveTemplate`; без них — `None`."""
    if isinstance(value, str):
        parts = _split_template(value)
        return LiveTemplate(parameter, value, parts) if parts else None
    if isinstance(value, (list, tuple)) and parameter.kind in ('str_list', 'value_list', 'bytes_list', 'weekdays'):
        split = tuple(_split_template(item) if isinstance(item, str) else None for item in value)
        if any(split):
            return LiveTemplate(parameter, tuple(value), split)
    return None


def is_number(value):
    """Число набора Value (int, float, Decimal, Fraction), но не bool."""
    return _is_number(value)
