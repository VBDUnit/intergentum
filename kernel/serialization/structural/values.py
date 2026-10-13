# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обход произвольного значения с памятью объектов: укладка и восстановление структур ЛЮБОЙ формы, вложенности и
топологии ссылок (заход 1.11а; `design_structural_serialization.md` §3.2а).

Значение — что угодно, что вызывающий хочет передать: словарь аргументов задания воркеру, список сообщений,
кортеж с метой, граф объектов с кольцами. Обход сохраняет форму (список остаётся списком, кортеж — кортежем,
множество — множеством, словарь — словарём, запись — записью) и **идентичность**: объект, встреченный дважды,
уезжает один раз и далее ссылкой, а у получателя становится одним объектом; кольцо ссылок любой топологии
(`a.Field1 = a; a.Field2 = b; b.Field = a`) — обычный случай, не ошибка. Элементарные значения базового слоя
проходят как есть; сущность с зарегистрированным видом — записью вида через тот же контекст (та же дедупликация
тел, то же удержание); обратно — запись зарегистрированного вида становится сущностью, запись с незарегистрированной
меткой — данные вызывающего (остаётся записью, поля обходятся).

Укладка — два прохода, как у любого сериализатора с памятью объектов (memo). **Разведка**: по идентичности
считается, сколько раз встречается каждый контейнер и каждая сущность (сильные ссылки держатся до конца, чтобы
идентификатор освобождённого объекта не достался новому; скаляры не запоминаются — Python их интернирует).
**Укладка**: объект с повторами при первом вхождении оборачивается служебной записью «общий объект №» с
содержимым внутри, при остальных — записью «ссылка на №»; объект без повторов едет как есть, байт-в-байт как
прежде. Номера — по порядку первого вхождения.

Восстановление — построение по требованию. Служебные записи «общий объект» заранее индексируются по номеру,
ссылка на ещё не построенный объект строит его из определения. Изменяемые контейнеры (список, словарь)
создаются пустыми заготовками сразу, а заполняются отложенно, после того как построено всё, что их содержит:
так собирается любое кольцо, которое мог собрать Python (`T = (M,); M = [C]; C = (T,)` — кортеж создаётся вокруг
пустой заготовки списка, список наполняется потом). Кольцо целиком из неизменяемых контейнеров Python собрать не
может — такое приходит только из чужих данных и даёт `ValueCycleError` с путём. Ссылка на номер без определения —
`StructureError`. Чужой тип — `UnsupportedValueError` с путём и именем типа; предел глубины — базового слоя.

Память объектов живёт один вызов укладки (один `pack_value_*`) и один вызов восстановления; дедупликация тел —
отдельно и ниже, по содержимому, на весь контекст: два разных чанка на одном теле дают две записи и одно тело.
"""
import collections

from kernel.serialization import format as fmt
from kernel.serialization.record import Record
from kernel.serialization.structural.registry import (StructureError, UnsupportedValueError, ValueCycleError,
                                                      kernel_find_structure_kind_non_atomic, kind_for_entity, kind_of)
from kernel.serialization.writer import WRITERS

#: Служебные записи обхода: общий объект (версия, номер, содержимое) и ссылка на него (версия, номер).
LABEL_SHARED_OBJECT = 0x0010
LABEL_OBJECT_LINK = 0x0011
VERSION = 1

#: Контейнеры, которые обход раскрывает — точные типы, как в таблице укладок базового слоя: подкласс (namedtuple,
#: свой список) — чужой тип, `UnsupportedValueError`, а не «не собирается» (ТЗ 1.15ж, пакет 4.5: SER-09).
_SEQUENCES = frozenset({list, tuple, set, frozenset})
#: Изменяемые контейнеры: у получателя — заготовка сразу, заполнение отложенно.
_MUTABLE = frozenset({list, dict})
#: Неизменяемые хешируемые контейнеры: в позиции ключа словаря или элемента множества едут телом, без служебной
#: записи общего объекта (запись ключом быть не может; тождество неизменяемого в этой позиции ненаблюдаемо —
#: ТЗ 1.15ж, пакет 4.5: SER-01).
_KEY_CONTAINERS = frozenset({tuple, frozenset})
#: Множества: их элементы — в позиции ключа.
_SETS = frozenset({set, frozenset})

#: Отложенное заполнение заготовки: сама заготовка, узел-источник, путь для диагностики.
_Fill = collections.namedtuple('_Fill', 'placeholder node path')


class _Trail:
    """Путь спуска и глубина — для диагностики и предела вложенности."""

    __slots__ = ('path', 'depth', 'max_depth')

    def __init__(self, max_depth=fmt.DEFAULT_MAX_DEPTH, path=()):
        self.path = list(path)
        self.depth = 0
        self.max_depth = max_depth

    def where(self):
        return 'корень' + ''.join(self.path)

    def enter(self):
        if self.depth >= self.max_depth:
            raise StructureError(f'{self.where()}: вложенность глубже предела {self.max_depth}')
        self.depth += 1

    def leave(self):
        self.depth -= 1

    def refuse(self, value):
        raise UnsupportedValueError(f'{self.where()}: тип {type(value).__name__} не является ни значением базового слоя, '
                                    f'ни сущностью с зарегистрированным видом структуры')


def _is_container(value):
    return type(value) in _SEQUENCES or type(value) is dict or isinstance(value, Record)


def _children_of(container):
    """Элементы контейнера для разведки и индексации: у словаря — ключи и значения, у записи — поля."""
    if type(container) is dict:
        return [item for pair in container.items() for item in pair]
    if isinstance(container, Record):
        return container.fields
    return container


def _rebuild(container, items, trail):
    """Собрать контейнер того же типа из обойдённых элементов; элемент множества, переставший быть хешируемым, —
    диагностируемый отказ."""
    try:
        return type(container)(items)
    except TypeError as error:
        raise StructureError(f'{trail.where()}: {type(container).__name__} не собирается из обойдённых элементов — '
                             f'{error}') from None


def _service_record(value):
    """Метка служебной записи обхода либо `None`; версия — реестром, состав полей — здесь."""
    if not isinstance(value, Record) or value.label not in (LABEL_SHARED_OBJECT, LABEL_OBJECT_LINK):
        return None
    kind_of(value)
    expected = 3 if value.label == LABEL_SHARED_OBJECT else 2
    if len(value.fields) != expected or type(value.fields[1]) is not int or value.fields[1] < 0:
        raise StructureError(f'служебная запись обхода 0x{value.label:04x}: ожидается {expected} полей и неотрицательный '
                             f'номер, получено {value.fields!r:.80}')
    return value.label


# --- укладка -------------------------------------------------------------------------------------------------------

class PackWalk:
    """Один вызов укладки: разведка повторов по идентичности, затем укладка с общими объектами и ссылками."""

    def __init__(self, context):
        self._context = context
        self._counts = {}
        self._keep = []
        self._numbers = {}
        self._surveyed = False
        self._trail = _Trail()

    # -- разведка ---------------------------------------------------------------------------------------------------

    def _survey(self, value):
        """Посчитать вхождения контейнеров и сущностей; на повторе — не спускаться (кольцо завершается само)."""
        if _is_container(value):
            children = _children_of(value)
        else:
            kind = kind_for_entity(value)
            if kind is None:
                return
            children = kind.children(value) if kind.children is not None else ()
        key = id(value)
        count = self._counts.get(key, 0)
        self._counts[key] = count + 1
        if count:
            return
        self._keep.append(value)
        self._trail.enter()
        for child in children:
            self._survey(child)
        self._trail.leave()

    def _shared_number(self, value):
        """Номер общего объекта: `(номер, впервые)`; объект без повторов — `(None, True)`."""
        key = id(value)
        if self._counts.get(key, 0) < 2:
            return None, True
        number = self._numbers.get(key)
        if number is not None:
            return number, False
        number = len(self._numbers)
        self._numbers[key] = number
        return number, True

    # -- укладка ----------------------------------------------------------------------------------------------------

    def pack(self, value, as_key=False):
        if not self._surveyed:
            self._surveyed = True
            self._survey(value)
            self._trail = _Trail()
        if as_key and type(value) in _KEY_CONTAINERS:
            return self._pack_key(value)
        number, first = self._shared_number(value)
        if not first:
            return Record(LABEL_OBJECT_LINK, (VERSION, number))
        packed = self._pack_body(value)
        if number is None:
            return packed
        return Record(LABEL_SHARED_OBJECT, (VERSION, number, packed))

    async def pack_async(self, value, as_key=False):
        if not self._surveyed:
            self._surveyed = True
            self._survey(value)
            self._trail = _Trail()
        if as_key and type(value) in _KEY_CONTAINERS:
            return self._pack_key(value)
        number, first = self._shared_number(value)
        if not first:
            return Record(LABEL_OBJECT_LINK, (VERSION, number))
        packed = await self._pack_body_async(value)
        if number is None:
            return packed
        return Record(LABEL_SHARED_OBJECT, (VERSION, number, packed))

    def _pack_key(self, value):
        """Неизменяемый контейнер в позиции ключа или элемента множества: телом, его элементы — тоже как ключи."""
        trail = self._trail
        trail.enter()
        try:
            items = []
            for index, item in enumerate(value):
                trail.path.append(f'[{index}]')
                items.append(self.pack(item, as_key=True))
                trail.path.pop()
            return _rebuild(value, items, trail)
        finally:
            trail.leave()

    def _pack_body(self, value):
        trail = self._trail
        if _is_container(value):
            trail.enter()
            try:
                return self._pack_container(value, self.pack)
            finally:
                trail.leave()
        kind = kind_for_entity(value)
        if kind is not None:
            return kind.pack(value, self._context)
        if type(value) in WRITERS:
            return value
        trail.refuse(value)

    async def _pack_body_async(self, value):
        trail = self._trail
        if _is_container(value):
            trail.enter()
            try:
                return await self._pack_container_async(value)
            finally:
                trail.leave()
        kind = kind_for_entity(value)
        if kind is not None:
            if kind.pack_async is not None:
                return await kind.pack_async(value, self._context)
            return kind.pack(value, self._context)
        if type(value) in WRITERS:
            return value
        trail.refuse(value)

    def _pack_container(self, value, recurse):
        trail = self._trail
        if type(value) in _SEQUENCES:
            in_set = type(value) in _SETS
            items = []
            for index, item in enumerate(value):
                trail.path.append(f'[{index}]')
                items.append(recurse(item, in_set))
                trail.path.pop()
            return _rebuild(value, items, trail)
        if type(value) is dict:
            out = {}
            for key, item in value.items():
                trail.path.append(f'[ключ {key!r}]')
                new_key = recurse(key, True)
                trail.path.pop()
                trail.path.append(f'[{key!r}]')
                out[new_key] = recurse(item)
                trail.path.pop()
            return out
        fields = []
        for index, item in enumerate(value.fields):
            trail.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(recurse(item))
            trail.path.pop()
        return Record(value.label, tuple(fields))

    async def _pack_container_async(self, value):
        trail = self._trail
        if type(value) in _SEQUENCES:
            in_set = type(value) in _SETS
            items = []
            for index, item in enumerate(value):
                trail.path.append(f'[{index}]')
                items.append(await self.pack_async(item, in_set))
                trail.path.pop()
            return _rebuild(value, items, trail)
        if type(value) is dict:
            out = {}
            for key, item in value.items():
                trail.path.append(f'[ключ {key!r}]')
                new_key = await self.pack_async(key, True)
                trail.path.pop()
                trail.path.append(f'[{key!r}]')
                out[new_key] = await self.pack_async(item)
                trail.path.pop()
            return out
        fields = []
        for index, item in enumerate(value.fields):
            trail.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(await self.pack_async(item))
            trail.path.pop()
        return Record(value.label, tuple(fields))


# --- восстановление ------------------------------------------------------------------------------------------------

class UnpackWalk:
    """Один вызов восстановления: индекс определений общих объектов, построение по требованию, заготовки
    изменяемых контейнеров с отложенным заполнением."""

    def __init__(self, context):
        self._context = context
        self._definitions = {}
        self._built = {}
        self._building = set()
        self._fills = collections.deque()
        self._indexed = False
        self._trail = _Trail()

    # -- индекс определений -----------------------------------------------------------------------------------------

    def _index(self, value, seen):
        """Собрать «номер → запись общего объекта» по всему значению; чистые данные, без построения."""
        if not _is_container(value):
            return
        key = id(value)
        if key in seen:
            return
        seen.add(key)
        self._trail.enter()
        if _service_record(value) == LABEL_SHARED_OBJECT:
            _version, number, inner = value.fields
            if number in self._definitions:
                raise StructureError(f'{self._trail.where()}: общий объект №{number} определён дважды')
            self._definitions[number] = inner
            self._index(inner, seen)
        else:
            for child in _children_of(value):
                self._index(child, seen)
        self._trail.leave()

    def _prepare(self, value):
        if not self._indexed:
            self._indexed = True
            self._index(value, set())
            self._trail = _Trail()

    def _definition(self, number):
        if number not in self._definitions:
            raise StructureError(f'{self._trail.where()}: ссылка на общий объект №{number}, которого в значении нет')
        return self._definitions[number]

    def _placeholder(self, number, inner):
        """Заготовка изменяемого контейнера: регистрируется сразу, заполняется отложенно."""
        placeholder = type(inner)()
        if number is not None:
            self._built[number] = placeholder
        self._fills.append(_Fill(placeholder, inner, tuple(self._trail.path)))
        return placeholder

    # -- синхронное построение --------------------------------------------------------------------------------------

    def unpack(self, value, outermost):
        self._prepare(value)
        result = self._build(value)
        if outermost:
            while self._fills:
                self._fill(self._fills.popleft())
        return result

    def _build(self, value):
        trail = self._trail
        if _service_record(value) is not None:
            return self._resolve(value.fields[1])
        if type(value) in _MUTABLE:
            return self._placeholder(None, value)
        if _is_container(value):
            if isinstance(value, Record) and kernel_find_structure_kind_non_atomic(value.label) is not None:
                return kind_of(value).unpack(value, self._context)
            trail.enter()
            try:
                return self._build_container(value)
            finally:
                trail.leave()
        if type(value) in WRITERS:
            return value
        trail.refuse(value)

    def _resolve(self, number):
        built = self._built.get(number)
        if built is not None or number in self._built:
            return built
        inner = self._definition(number)
        if type(inner) in _MUTABLE:
            return self._placeholder(number, inner)
        if number in self._building:
            raise ValueCycleError(f'{self._trail.where()}: кольцо через общий объект №{number} целиком из неизменяемых '
                                  f'контейнеров — такой граф собрать нельзя')
        self._building.add(number)
        try:
            built = self._build(inner)
        finally:
            self._building.discard(number)
        self._built[number] = built
        return built

    def _build_container(self, value):
        trail = self._trail
        if type(value) in _SEQUENCES:
            items = []
            for index, item in enumerate(value):
                trail.path.append(f'[{index}]')
                items.append(self._build(item))
                trail.path.pop()
            return _rebuild(value, items, trail)
        fields = []
        for index, item in enumerate(value.fields):
            trail.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(self._build(item))
            trail.path.pop()
        return Record(value.label, tuple(fields))

    def _fill(self, fill):
        self._trail = _Trail(path=fill.path)
        trail = self._trail
        trail.enter()
        if type(fill.node) is dict:
            for key, item in fill.node.items():
                trail.path.append(f'[ключ {key!r}]')
                new_key = self._build(key)
                trail.path.pop()
                trail.path.append(f'[{key!r}]')
                fill.placeholder[new_key] = self._build(item)
                trail.path.pop()
        else:
            for index, item in enumerate(fill.node):
                trail.path.append(f'[{index}]')
                fill.placeholder.append(self._build(item))
                trail.path.pop()
        trail.leave()

    # -- асинхронное построение (сущности с телами из файлов) -------------------------------------------------------

    async def unpack_async(self, value, outermost):
        self._prepare(value)
        result = await self._build_async(value)
        if outermost:
            while self._fills:
                await self._fill_async(self._fills.popleft())
        return result

    async def _build_async(self, value):
        trail = self._trail
        if _service_record(value) is not None:
            return await self._resolve_async(value.fields[1])
        if type(value) in _MUTABLE:
            return self._placeholder(None, value)
        if _is_container(value):
            if isinstance(value, Record) and kernel_find_structure_kind_non_atomic(value.label) is not None:
                kind = kind_of(value)
                if kind.unpack_async is not None:
                    return await kind.unpack_async(value, self._context)
                return kind.unpack(value, self._context)
            trail.enter()
            try:
                return await self._build_container_async(value)
            finally:
                trail.leave()
        if type(value) in WRITERS:
            return value
        trail.refuse(value)

    async def _resolve_async(self, number):
        built = self._built.get(number)
        if built is not None or number in self._built:
            return built
        inner = self._definition(number)
        if type(inner) in _MUTABLE:
            return self._placeholder(number, inner)
        if number in self._building:
            raise ValueCycleError(f'{self._trail.where()}: кольцо через общий объект №{number} целиком из неизменяемых '
                                  f'контейнеров — такой граф собрать нельзя')
        self._building.add(number)
        try:
            built = await self._build_async(inner)
        finally:
            self._building.discard(number)
        self._built[number] = built
        return built

    async def _build_container_async(self, value):
        trail = self._trail
        if type(value) in _SEQUENCES:
            items = []
            for index, item in enumerate(value):
                trail.path.append(f'[{index}]')
                items.append(await self._build_async(item))
                trail.path.pop()
            return _rebuild(value, items, trail)
        fields = []
        for index, item in enumerate(value.fields):
            trail.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(await self._build_async(item))
            trail.path.pop()
        return Record(value.label, tuple(fields))

    async def _fill_async(self, fill):
        self._trail = _Trail(path=fill.path)
        trail = self._trail
        trail.enter()
        if type(fill.node) is dict:
            for key, item in fill.node.items():
                trail.path.append(f'[ключ {key!r}]')
                new_key = await self._build_async(key)
                trail.path.pop()
                trail.path.append(f'[{key!r}]')
                fill.placeholder[new_key] = await self._build_async(item)
                trail.path.pop()
        else:
            for index, item in enumerate(fill.node):
                trail.path.append(f'[{index}]')
                fill.placeholder.append(await self._build_async(item))
                trail.path.pop()
        trail.leave()


def refuse_service_pack(value, context):
    raise StructureError('служебные записи обхода (общий объект, ссылка) рождает сам обход значений')


def refuse_service_unpack(record, context):
    raise StructureError('служебные записи обхода (общий объект, ссылка) восстанавливаются только обходом значений')


__all__ = ['PackWalk', 'UnpackWalk', 'LABEL_SHARED_OBJECT', 'LABEL_OBJECT_LINK']
