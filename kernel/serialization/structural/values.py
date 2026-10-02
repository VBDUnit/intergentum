# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обход произвольного значения: укладка и восстановление структур ЛЮБОЙ формы и вложенности (заход 1.11а;
`design_structural_serialization.md` §3.2а).

Значение — что угодно, что вызывающий хочет передать: словарь аргументов задания воркеру, список сообщений,
кортеж с метой. Обход сохраняет форму (список остаётся списком, кортеж — кортежем, множество — множеством,
словарь — словарём, запись — записью), элементарные значения базового слоя пропускает как есть, а каждую
сущность с зарегистрированным видом заменяет записью этого вида (укладка) либо каждую запись
зарегистрированного вида — сущностью (восстановление). Запись с незарегистрированной меткой — данные
вызывающего: остаётся записью, поля обходятся.

Защита, как у писателя базового слоя: путь спуска для диагностики, множество идентичностей контейнеров на пути —
кольцо ссылок (`a.Field1 = a; a.Field2 = b; b.Field = a`) даёт `ValueCycleError` с путём до места замыкания, не
бесконечную рекурсию; общая ветка без кольца (один список дважды в разных местах) законна и укладывается дважды
(дедупликацию тел делает контекст); предел глубины — тот же, что у базового слоя. Чужой тип —
`UnsupportedValueError` с путём и именем типа. Обходчик состояния передачи не держит: режимы, дедупликация,
удержание, ядро — у контекста, которому он передаёт сущности.
"""
from kernel.serialization import format as fmt
from kernel.serialization.record import Record
from kernel.serialization.structural.registry import (StructureError, UnsupportedValueError, ValueCycleError,
                                                      kernel_find_structure_kind_non_atomic, kind_for_entity, kind_of)
from kernel.serialization.writer import WRITERS

#: Контейнеры, которые обход раскрывает (точные типы — как в таблице укладок базового слоя).
_SEQUENCES = (list, tuple, set, frozenset)


class _Walk:
    """Один обход: путь спуска, идентичности контейнеров на пути, глубина."""

    __slots__ = ('path', 'on_path', 'depth', 'max_depth')

    def __init__(self, max_depth=fmt.DEFAULT_MAX_DEPTH):
        self.path = []
        self.on_path = set()
        self.depth = 0
        self.max_depth = max_depth

    def where(self):
        return 'корень' + ''.join(self.path)

    def enter(self, container):
        if id(container) in self.on_path:
            raise ValueCycleError(f'{self.where()}: кольцо ссылок — {type(container).__name__} уже лежит выше по этому '
                                  f'пути; граф с кольцами не передаётся')
        if self.depth >= self.max_depth:
            raise StructureError(f'{self.where()}: вложенность глубже предела {self.max_depth}')
        self.depth += 1
        self.on_path.add(id(container))

    def leave(self, container):
        self.depth -= 1
        self.on_path.discard(id(container))

    def refuse(self, value):
        raise UnsupportedValueError(f'{self.where()}: тип {type(value).__name__} не является ни значением базового слоя, '
                                    f'ни сущностью с зарегистрированным видом структуры')


def _leaf_pack(value, context, walk):
    """Лист укладки: элементарное значение — как есть; сущность — запись её вида; иначе отказ."""
    kind = kind_for_entity(value)
    if kind is not None:
        return True, kind
    if type(value) in WRITERS:
        return False, value
    walk.refuse(value)


def _leaf_unpack(value, walk):
    """Лист восстановления: элементарное значение — как есть; иначе отказ (записи разбираются выше)."""
    if type(value) in WRITERS:
        return value
    walk.refuse(value)


def _rebuild(container, items, walk):
    """Собрать контейнер того же типа из обойдённых элементов; элемент множества, переставший быть хешируемым
    (сущность стала записью с изменяемыми полями), — диагностируемый отказ."""
    try:
        return type(container)(items)
    except TypeError as error:
        raise StructureError(f'{walk.where()}: {type(container).__name__} не собирается из обойдённых элементов — '
                             f'{error}') from None


def _registered_record(value):
    """Запись зарегистрированного вида — сущность на восстановлении; прочие записи — данные."""
    return isinstance(value, Record) and kernel_find_structure_kind_non_atomic(value.label) is not None


# --- обход контейнеров: один на укладку и восстановление; листья и «непрозрачная запись» — параметры -----------

def _walk(value, walk, leaf, recurse, opaque_record):
    """Раскрыть контейнер и собрать его заново из `recurse(элемент)`; не контейнер — `leaf(значение)`.
    Запись, для которой `opaque_record` истинен, — лист (на восстановлении это запись зарегистрированного вида)."""
    if isinstance(value, _SEQUENCES):
        walk.enter(value)
        items = []
        for index, item in enumerate(value):
            walk.path.append(f'[{index}]')
            items.append(recurse(item))
            walk.path.pop()
        walk.leave(value)
        return _rebuild(value, items, walk)
    if type(value) is dict:
        walk.enter(value)
        out = {}
        for key, item in value.items():
            walk.path.append(f'[ключ {key!r}]')
            new_key = recurse(key)
            walk.path.pop()
            walk.path.append(f'[{key!r}]')
            out[new_key] = recurse(item)
            walk.path.pop()
        walk.leave(value)
        return out
    if isinstance(value, Record) and not opaque_record(value):
        walk.enter(value)
        fields = []
        for index, item in enumerate(value.fields):
            walk.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(recurse(item))
            walk.path.pop()
        walk.leave(value)
        return Record(value.label, tuple(fields))
    return leaf(value)


async def _walk_async(value, walk, leaf, recurse, opaque_record):
    """То же, что `_walk`, для корутин: `recurse` и `leaf` — корутины (сущности с телами из файлов)."""
    if isinstance(value, _SEQUENCES):
        walk.enter(value)
        items = []
        for index, item in enumerate(value):
            walk.path.append(f'[{index}]')
            items.append(await recurse(item))
            walk.path.pop()
        walk.leave(value)
        return _rebuild(value, items, walk)
    if type(value) is dict:
        walk.enter(value)
        out = {}
        for key, item in value.items():
            walk.path.append(f'[ключ {key!r}]')
            new_key = await recurse(key)
            walk.path.pop()
            walk.path.append(f'[{key!r}]')
            out[new_key] = await recurse(item)
            walk.path.pop()
        walk.leave(value)
        return out
    if isinstance(value, Record) and not opaque_record(value):
        walk.enter(value)
        fields = []
        for index, item in enumerate(value.fields):
            walk.path.append(f'[запись 0x{value.label:04x}][{index}]')
            fields.append(await recurse(item))
            walk.path.pop()
        walk.leave(value)
        return Record(value.label, tuple(fields))
    return await leaf(value)


def _never(value):
    return False


# --- укладка -------------------------------------------------------------------------------------------------------

def pack_value(value, context, walk=None):
    """Значение любой формы → то же с сущностями-записями; тело из файла байтами — `PackNeedsAsyncError`."""
    walk = walk or _Walk()

    def leaf(item):
        is_entity, found = _leaf_pack(item, context, walk)
        return found.pack(item, context) if is_entity else found
    return _walk(value, walk, leaf, lambda item: pack_value(item, context, walk), _never)


async def pack_value_async(value, context, walk=None):
    walk = walk or _Walk()

    async def leaf(item):
        is_entity, found = _leaf_pack(item, context, walk)
        if not is_entity:
            return found
        if found.pack_async is not None:
            return await found.pack_async(item, context)
        return found.pack(item, context)
    return await _walk_async(value, walk, leaf, lambda item: pack_value_async(item, context, walk), _never)


# --- восстановление ------------------------------------------------------------------------------------------------

def unpack_value(value, context, walk=None):
    """Значение любой формы с записями зарегистрированных видов → то же с живыми сущностями."""
    walk = walk or _Walk()

    def leaf(item):
        if _registered_record(item):
            return kind_of(item).unpack(item, context)
        return _leaf_unpack(item, walk)
    return _walk(value, walk, leaf, lambda item: unpack_value(item, context, walk), _registered_record)


async def unpack_value_async(value, context, walk=None):
    walk = walk or _Walk()

    async def leaf(item):
        if _registered_record(item):
            kind = kind_of(item)
            if kind.unpack_async is not None:
                return await kind.unpack_async(item, context)
            return kind.unpack(item, context)
        return _leaf_unpack(item, walk)
    return await _walk_async(value, walk, leaf, lambda item: unpack_value_async(item, context, walk), _registered_record)


__all__ = ['pack_value', 'unpack_value', 'pack_value_async', 'unpack_value_async']
