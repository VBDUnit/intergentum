# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слияние умолчаний и текущего файла настроек (ТЗ `TZ_kernel_settings_storage_and_timers` §3.1).

Умолчания — из поставки, текущий файл — из папки настроек пользователя. Результат — дерево умолчаний, поверх него
каждый ключ текущего файла. Правила:
- набор сущностей (путь из `entity_paths`) берётся из текущего файла целиком: удалённую человеком сущность иначе не
  отличить от «не меняли»;
- ключа уже нет в умолчаниях (модуль убрал настройку) — значение не применяется, путь — в `obsolete`;
- тип значения не подходит умолчанию — действует умолчание, путь — в `mismatched` (целое годится для дробного, но не
  булево для целого: в Python `True` — тоже `int`);
- `report_missing` (режим полной копии): листья умолчаний, которых нет в текущем файле, — в `missing`.
Чистая либа: файлов не читает, оповещений не шлёт — решает вызывающий.
"""
import copy
from collections import namedtuple

__all__ = ('MergeResult', 'merge_settings')

#: Итог слияния: значения и пути, требующие доклада (кортежи путей, отсортированы).
MergeResult = namedtuple('MergeResult', 'values obsolete mismatched missing')


def merge_settings(defaults, current, entity_paths, *, report_missing=False):
    values = copy.deepcopy(defaults)
    obsolete, mismatched = [], []
    _overlay(values, current, (), frozenset(entity_paths), obsolete, mismatched)
    missing = []
    if report_missing:
        _missing(defaults, current, (), frozenset(entity_paths), missing)
    return MergeResult(values, tuple(sorted(obsolete)), tuple(sorted(mismatched)), tuple(sorted(missing)))


def _overlay(target, overlay, path, entities, obsolete, mismatched):
    for key, value in overlay.items():
        here = path + (key,)
        if here in entities:
            if key in target and not _same_kind(target[key], value):
                mismatched.append(here)
            else:
                target[key] = copy.deepcopy(value)
            continue
        if key not in target:
            obsolete.append(here)
            continue
        base = target[key]
        if isinstance(base, dict) and isinstance(value, dict):
            _overlay(base, value, here, entities, obsolete, mismatched)
        elif _fits(base, value):
            target[key] = copy.deepcopy(value)
        else:
            mismatched.append(here)


def _fits(default, value):
    """Значение подходит типу умолчания: булево — только булево; целое — для целого и дробного; таблица — только
    таблица; остальное — тот же тип."""
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float))
    if isinstance(default, int):
        return isinstance(value, int)
    if isinstance(default, (list, tuple)):
        return isinstance(value, (list, tuple))
    return type(value) is type(default)


def _same_kind(default, value):
    """Набор сущностей: таблица к таблице, массив таблиц к массиву."""
    if isinstance(default, dict):
        return isinstance(value, dict)
    if isinstance(default, (list, tuple)):
        return isinstance(value, (list, tuple))
    return False


def _missing(defaults, current, path, entities, out):
    for key, value in defaults.items():
        here = path + (key,)
        if here in entities:
            if key not in current:
                out.append(here)
            continue
        if key not in current:
            out.append(here)
        elif isinstance(value, dict) and isinstance(current[key], dict):
            _missing(value, current[key], here, entities, out)
