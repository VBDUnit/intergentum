# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.table — таблица свойств строк (граней, вершин): словарь на строку, хранение колонками.

АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §3.1. Снаружи строка ведёт себя как словарь `ключ → значение`
(`row["debug_color"]`, `row.get("debug_id", 0)`, `"uv.0" in row`). Внутри на всю таблицу один
словарь `ключ → (компоненты, данные)`: числа — плотный `array`, прочее — список Python. Так
100 000 граней — несколько массивов, а не 100 000 словарей.

Формат колонки `(компоненты, данные)` совпадает с форматом `Mesh.channels`, поэтому таблица вершин
меша — это обёртка (`wrap`) над тем же словарём каналов, а не копия.
"""
import array as _array

from ..core.errors import MalformedError


def _check_column(count, key, data, components):
    if not isinstance(key, str) or not key:
        raise MalformedError("ключ свойства — непустая строка")
    if not isinstance(components, int) or components < 1:
        raise MalformedError("ключ %r: число компонент — целое ≥ 1" % key)
    if isinstance(data, _array.array):
        if len(data) != count * components:
            raise MalformedError("ключ %r: длина колонки %d ≠ %d строк × %d компонент"
                                 % (key, len(data), count, components))
    elif isinstance(data, list):
        if components != 1:
            raise MalformedError("ключ %r: объектная колонка (список) — одна компонента" % key)
        if len(data) != count:
            raise MalformedError("ключ %r: длина списка %d ≠ %d строк" % (key, len(data), count))
    else:
        raise MalformedError("ключ %r: колонка — array или list" % key)


class PropertyTable:
    """Таблица свойств: `count` строк, колонки по ключам."""
    def persist_args(self):
        """m3d: число строк и колонки `ключ → (компоненты, данные)`."""
        return {"count": self.count, "columns": dict(self._cols)}
    __slots__ = ("count", "_cols")

    def __init__(self, count, columns=None):
        if not isinstance(count, int) or count < 0:
            raise MalformedError("число строк таблицы — целое ≥ 0")
        self.count = count
        self._cols = {}
        if columns:
            for key, (comp, data) in columns.items():
                self.add(key, data, comp)

    @classmethod
    def wrap(cls, count, columns):
        """Таблица поверх СУЩЕСТВУЮЩЕГО словаря колонок (общий объект, не копия)."""
        t = cls.__new__(cls)
        t.count = count
        t._cols = columns
        return t

    # ——— колонки ————————————————————————————————————————————————————————
    def add(self, key, data, components=1):
        """Добавить (или заменить) колонку. data — array (числа) или list (объекты)."""
        _check_column(self.count, key, data, components)
        self._cols[key] = (components, data)
        return self

    def remove(self, key):
        self._cols.pop(key, None)

    def columns(self):
        """Словарь колонок `ключ → (компоненты, данные)` — живой, не копия."""
        return self._cols

    def column(self, key):
        """(компоненты, данные) или None."""
        return self._cols.get(key)

    def keys(self):
        return set(self._cols)

    def __len__(self):
        return self.count

    def __contains__(self, key):
        return key in self._cols

    # ——— значения ————————————————————————————————————————————————————————
    def value(self, i, key):
        """Значение ключа в строке i: скаляр (1 компонента) или кортеж. Нет ключа — KeyError."""
        comp, data = self._cols[key]
        if comp == 1:
            return data[i]
        b = i * comp
        return tuple(data[b:b + comp])

    def set(self, i, key, value):
        """Записать значение ключа в строке i (колонка должна существовать)."""
        if not (0 <= i < self.count):
            raise MalformedError("строка %d вне таблицы из %d" % (i, self.count))
        col = self._cols.get(key)
        if col is None:
            raise MalformedError("нет колонки %r (сначала add)" % key)
        comp, data = col
        if comp == 1:
            data[i] = value
            return
        vals = tuple(value)
        if len(vals) != comp:
            raise MalformedError("ключ %r: ждали %d компонент, дали %d" % (key, comp, len(vals)))
        b = i * comp
        for k in range(comp):
            data[b + k] = vals[k]

    def append_row(self, values):
        """Дописать строку: `values` — {ключ: значение} РОВНО по ключам таблицы (без умолчаний: у
        колонки нет «нет значения»). Для атомов, растящих топологию на месте (АРХ §22.7а)."""
        if set(values) != set(self._cols):
            raise MalformedError("append_row: нужны ровно ключи %s, дали %s"
                                 % (sorted(self._cols), sorted(values)))
        staged = []
        for key, (comp, data) in self._cols.items():
            v = values[key]
            if isinstance(data, list):
                staged.append((data, None, v))
                continue
            vals = tuple(v) if isinstance(v, (tuple, list)) else (v,)
            if len(vals) != comp:
                raise MalformedError("ключ %r: ждали %d компонент, дали %d" % (key, comp, len(vals)))
            staged.append((data, vals, None))
        for data, vals, obj in staged:                # проверено всё — теперь пишем
            if vals is None:
                data.append(obj)
            else:
                data.extend(vals)
        self.count += 1

    def row(self, i):
        if not (0 <= i < self.count):
            raise MalformedError("строка %d вне таблицы из %d" % (i, self.count))
        return _Row(self, i)

    # ——— производные таблицы ———————————————————————————————————————————————
    def subset(self, rows):
        """Новая таблица из строк `rows` (в этом порядке; повторы допустимы)."""
        rows = list(rows)
        out = PropertyTable(len(rows))
        for key, (comp, data) in self._cols.items():
            if isinstance(data, list):
                out._cols[key] = (comp, [data[r] for r in rows])
                continue
            nd = _array.array(data.typecode)
            for r in rows:
                b = r * comp
                nd.extend(data[b:b + comp])
            out._cols[key] = (comp, nd)
        return out

    def copy(self):
        out = PropertyTable(self.count)
        for key, (comp, data) in self._cols.items():
            out._cols[key] = (comp, list(data) if isinstance(data, list)
                              else _array.array(data.typecode, data))
        return out

    def __repr__(self):
        return "PropertyTable(%d строк, ключи=%s)" % (self.count, sorted(self._cols))


class _Row:
    """Строка таблицы как словарь (лёгкое представление над колонками)."""
    __slots__ = ("_t", "_i")

    def __init__(self, table, i):
        self._t = table
        self._i = i

    def __getitem__(self, key):
        return self._t.value(self._i, key)

    def __setitem__(self, key, value):
        self._t.set(self._i, key, value)

    def get(self, key, default=None):
        if key in self._t._cols:
            return self._t.value(self._i, key)
        return default

    def __contains__(self, key):
        return key in self._t._cols

    def keys(self):
        return self._t.keys()

    def items(self):
        return [(k, self._t.value(self._i, k)) for k in self._t._cols]

    def __repr__(self):
        return "{%s}" % ", ".join("%r: %r" % kv for kv in self.items())


def concat_tables(tables):
    """Склеить таблицы подряд (строки первой, потом второй, …). Остаются ключи, общие для ВСЕХ
    частей с одинаковым числом компонент: ключ, которого нет у части, у её строк не определён,
    а колонка не умеет «нет значения в строке» — поэтому такой ключ не переносится."""
    tables = list(tables)
    total = sum(len(t) for t in tables)
    out = PropertyTable(total)
    if not tables:
        return out
    common = set(tables[0].keys())
    for t in tables[1:]:
        common &= t.keys()
    for key in sorted(common):
        comps = {t.column(key)[0] for t in tables}
        kinds = {isinstance(t.column(key)[1], list) for t in tables}
        if len(comps) != 1 or len(kinds) != 1:
            continue
        comp = comps.pop()
        if kinds.pop():
            data = []
            for t in tables:
                data.extend(t.column(key)[1])
        else:
            codes = {t.column(key)[1].typecode for t in tables}
            data = _array.array(codes.pop() if len(codes) == 1 else "d")
            for t in tables:
                data.extend(t.column(key)[1])
        out._cols[key] = (comp, data)
    return out
