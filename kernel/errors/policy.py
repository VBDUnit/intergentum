# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Политики ошибок — `error_processing.toml` (арх 080 §4; формат — вердикт 5 открытия 1.16).

```toml
[kinds.tool_body_error]
critical = "shutdown"
noncritical = "log"

[modules.files]
tool_body_error = "log"
```

Нет файла или строки — умолчания 080 §4: критический виновник → `shutdown`, некритический → `log`. Разбор — до сборки
ядра (файл читает `main`); не по форме — `ErrorPoliciesError` с местом. Перекрытие для модуля, которого нет в этой
конфигурации, — не ошибка: состав модулей меняется, а файл политик тот же.
"""
import dataclasses
import types

from kernel.errors.kinds import ErrorAction, ErrorKind

#: Колонки класса: действие для критического и некритического виновника.
CRITICAL = 'critical'
NONCRITICAL = 'noncritical'
SECTIONS = ('kinds', 'modules')
#: Умолчания концепта 080 «Политики реакции».
DEFAULTS = types.MappingProxyType({CRITICAL: ErrorAction.SHUTDOWN, NONCRITICAL: ErrorAction.LOG})


class ErrorPoliciesError(ValueError):
    """`error_processing.toml` не по форме — с местом (секция, ключ) и допустимыми значениями."""


def _kind(name, where):
    try:
        return ErrorKind(name)
    except ValueError:
        raise ErrorPoliciesError(f'{where}: класса ошибки «{name}» нет; есть: {", ".join(k.value for k in ErrorKind)}') from None


def _action(value, where):
    try:
        return ErrorAction(value)
    except ValueError:
        raise ErrorPoliciesError(f'{where}: действия «{value}» нет; есть: '
                                 f'{", ".join(a.value for a in ErrorAction)}') from None


@dataclasses.dataclass(frozen=True, slots=True)
class ErrorPolicies:
    """Разобранные политики: `kinds[класс][колонка]` и `modules[модуль][класс]` — неизменяемые словари."""

    kinds: types.MappingProxyType
    modules: types.MappingProxyType

    @classmethod
    def from_raw(cls, raw):
        """Политики из словаря после `tomllib`; `None` — умолчания."""
        if raw is None:
            raw = {}
        if isinstance(raw, ErrorPolicies):
            return raw
        if not isinstance(raw, dict):
            raise ErrorPoliciesError(f'error_processing.toml: ожидалась таблица, получено {type(raw).__name__}')
        extra = set(raw) - set(SECTIONS)
        if extra:
            raise ErrorPoliciesError(f'error_processing.toml: секций {sorted(extra)} нет; есть: {", ".join(SECTIONS)}')
        kinds = {}
        for name, columns in raw.get('kinds', {}).items():
            where = f'[kinds.{name}]'
            kind = _kind(name, where)
            if not isinstance(columns, dict):
                raise ErrorPoliciesError(f'{where}: ожидалась таблица с ключами {CRITICAL} / {NONCRITICAL}, '
                                         f'получено {columns!r} ({name})')
            unknown = set(columns) - {CRITICAL, NONCRITICAL}
            if unknown:
                raise ErrorPoliciesError(f'{where}: ключей {sorted(unknown)} нет; есть: {CRITICAL}, {NONCRITICAL}')
            kinds[kind] = types.MappingProxyType({column: _action(value, f'{where}.{column}')
                                                  for column, value in columns.items()})
        modules = {}
        for module, overrides in raw.get('modules', {}).items():
            where = f'[modules.{module}]'
            if not isinstance(overrides, dict):
                raise ErrorPoliciesError(f'{where}: ожидалась таблица «класс = действие», получено {overrides!r} '
                                         f'({module})')
            modules[module.casefold()] = types.MappingProxyType(
                {_kind(name, f'{where}.{name}'): _action(value, f'{where}.{name}') for name, value in overrides.items()})
        return cls(types.MappingProxyType(kinds), types.MappingProxyType(modules))

    def action(self, kind, culprit, *, critical):
        """Действие для класса `kind`, виновника `culprit` и его критичности: модульное перекрытие → классовая колонка →
        умолчание."""
        kind = ErrorKind(kind)
        override = self.modules.get(culprit.casefold())
        if override is not None and kind in override:
            return override[kind]
        column = CRITICAL if critical else NONCRITICAL
        configured = self.kinds.get(kind)
        if configured is not None and column in configured:
            return configured[column]
        return DEFAULTS[column]
