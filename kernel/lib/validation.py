# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Валидатор ядра — данные извне в типизированный объект (арх 000 «Дисциплина типизации»; ТЗ 1.13 §1 п.6).

Схема — `dataclass` с аннотациями; значение — то, что дал `tomllib` или другой разбор: словари, списки, скаляры.
Проверка рекурсивна по аннотациям: скаляры Value-набора (`int`, `float` — принимает `int`, `bool` — не число,
`str`, `None`), `list[T]`, `tuple[T, ...]`, `dict[str, T]`, `T | None`, вложенные dataclass; неизвестный ключ —
ошибка (опечатка в настройке не должна пропасть молча); отсутствующее поле без умолчания — ошибка. Каждая ошибка —
`ValidationError` с путём до поля (`[module].requires_modules[2]`), чтобы человек нашёл строку в файле.

Чистая либа без постфикса: мира не знает, ядра не импортирует. Схемы движка правил и мультимодальности — про
другое (виды узлов, структуры эффекторов) и этой либой не заменяются.
"""
import dataclasses
import types
import typing

__all__ = ('ValidationError', 'validate')

_NONE = type(None)


class ValidationError(ValueError):
    """Значение не по схеме: `path` — путь до поля от корня (`where` вызывающего)."""

    def __init__(self, path, text):
        super().__init__(f'{path}: {text}')
        self.path = path


def validate(value, schema, *, where):
    """Проверить `value` по dataclass-схеме `schema`; вернуть экземпляр схемы. `where` — корень пути в ошибках."""
    if not (isinstance(schema, type) and dataclasses.is_dataclass(schema)):
        raise TypeError(f'схема валидатора — класс dataclass, получено {schema!r}')
    return _dataclass(value, schema, where)


def _dataclass(value, schema, path):
    if not isinstance(value, dict):
        raise ValidationError(path, f'ожидается таблица ({schema.__name__}), получено {type(value).__name__}')
    hints = typing.get_type_hints(schema)
    fields = {field.name: field for field in dataclasses.fields(schema)}
    unknown = sorted(set(value) - set(fields))
    if unknown:
        raise ValidationError(f'{path}.{unknown[0]}', f'неизвестный ключ (допустимые: {", ".join(sorted(fields))})')
    values = {}
    for name, field in fields.items():
        child = f'{path}.{name}'
        if name in value:
            values[name] = _check(value[name], hints[name], child)
        elif field.default is not dataclasses.MISSING:
            values[name] = field.default
        elif field.default_factory is not dataclasses.MISSING:
            values[name] = field.default_factory()
        else:
            raise ValidationError(child, 'обязательное поле отсутствует')
    return schema(**values)


def _check(value, hint, path):
    origin = typing.get_origin(hint)
    if origin in (types.UnionType, typing.Union):
        options = typing.get_args(hint)
        if value is None and _NONE in options:
            return None
        errors = []
        for option in options:
            if option is _NONE:
                continue
            try:
                return _check(value, option, path)
            except ValidationError as error:
                errors.append(str(error))
        raise ValidationError(path, f'ни один из допустимых видов не подошёл: {"; ".join(errors)}')
    if origin is list or origin is tuple:
        if not isinstance(value, (list, tuple)):
            raise ValidationError(path, f'ожидается список, получено {type(value).__name__}')
        args = typing.get_args(hint)
        item_hint = args[0] if args else typing.Any
        items = [_check(item, item_hint, f'{path}[{index}]') for index, item in enumerate(value)]
        return items if origin is list else tuple(items)
    if origin is dict:
        if not isinstance(value, dict):
            raise ValidationError(path, f'ожидается таблица, получено {type(value).__name__}')
        args = typing.get_args(hint)
        key_hint, item_hint = (args if len(args) == 2 else (typing.Any, typing.Any))
        out = {}
        for key, item in value.items():
            child = f'{path}.{key}'
            _check(key, key_hint, child)
            out[key] = _check(item, item_hint, child)
        return out
    if hint is typing.Any:
        return value
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _dataclass(value, hint, path)
    if hint is bool:
        if not isinstance(value, bool):
            raise ValidationError(path, f'ожидается true/false, получено {type(value).__name__}')
        return value
    if hint is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(path, f'ожидается целое, получено {type(value).__name__}')
        return value
    if hint is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(path, f'ожидается число, получено {type(value).__name__}')
        return float(value)
    if hint is str:
        if not isinstance(value, str):
            raise ValidationError(path, f'ожидается строка, получено {type(value).__name__}')
        return value
    if hint is _NONE:
        if value is not None:
            raise ValidationError(path, f'ожидается пусто, получено {type(value).__name__}')
        return None
    raise TypeError(f'{path}: аннотация {hint!r} не поддерживается валидатором ядра')
