# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена и значения глобальных переменных — проверка на записи по концепту 040 «Менеджер глобальных переменных».

Набор значений (концепт 040): `None`, `bool`, `int` (от −2¹⁰²⁴ до +2¹⁰²⁴), `float` (64 бита), `Decimal` (мантисса ≤ 256
знаков, число знаков экспоненты ≤ 1000), `datetime`, `timedelta`, `str` (≤ 2¹⁶ символов), `list`/`tuple`/`dict`/`set`
(≤ 2¹⁶ элементов; множество — концепт 040, внесено по вердикту 1.8). Вложенных
коллекций нет: внутри коллекции — только скаляры набора; ключи словаря — скаляры. `frozenset` и дроби в перечень не
входят — отказ (`frozenset` вернулся бы из 078 обычным `set` — тип не восстановился бы).
Имя — строка, сравнение без учёта регистра (casefold); ядерный префикс `kernel_` — регистронезависимо.
Модуль без зависимостей от ядра: его импортируют тела актов.
"""
import datetime
import decimal

from kernel.globals.errors import GlobalVariableNameError, GlobalVariableValueError
from kernel.lib.names import KERNEL_PREFIX

#: Ключ карантина ядра, под которым менеджер глобальных отдаёт телам актов крючки журнала (`GlobalsHooks`): один
#: контракт менеджера и тела — одно объявление.
HOOKS_KEY = 'global.var.hooks'
#: Ключ карантина ядра для рабочих часов процесса (`kernel/globals/pause.py::PauseClock`): их читает тело акта
#: `sys.time.work`, ведёт менеджер глобальных — владелец флага паузы (ТЗ 1.15з §2.2).
PAUSE_CLOCK_KEY = 'globals.pause_clock'
#: Ключ карантина ядра для чтения флага паузы без журнала (функция без аргументов → bool): кладёт тело
#: `global.var.open`, снимает `global.var.close` — хранилище трогает только код актов `global.var.*`.
PAUSE_FLAG_KEY = 'global.var.pause_flag'
# Ядерный префикс `KERNEL_PREFIX` (арх 040 §5.1) — из `kernel/lib/names.py`: писать такие имена может только ядро и
# `kernel_set_global_variable_atomic`.
#: Предел длины имени в символах: канон числа не называет; 1024 — с запасом на осмысленные имена, при этом имя
#: хранится в каждом блоке значения (сверка при поиске) и не должно раздувать сегмент.
NAME_MAX = 1024
#: Пределы концепта 040.
INT_LIMIT = 2 ** 1024
STRING_MAX = 2 ** 16
COLLECTION_MAX = 2 ** 16
DECIMAL_DIGITS_MAX = 256
DECIMAL_EXPONENT_DIGITS_MAX = 1000

_SCALARS = (type(None), bool, int, float, decimal.Decimal, str, datetime.datetime, datetime.timedelta)
_COLLECTIONS = (list, tuple, dict, set)


def normalize_name(name):
    """Имя → casefold-форма; недопустимое — `GlobalVariableNameError`."""
    if type(name) is not str:
        raise GlobalVariableNameError(f'имя глобальной переменной — строка, получено {type(name).__name__}')
    if not name:
        raise GlobalVariableNameError('имя глобальной переменной пустое')
    if len(name) > NAME_MAX:
        raise GlobalVariableNameError(f'имя глобальной переменной длиннее {NAME_MAX} символов ({len(name)})')
    folded = name.casefold()
    try:
        folded.encode('utf-8')
    except UnicodeEncodeError:
        raise GlobalVariableNameError(f'имя глобальной переменной {name!r} не кодируется в UTF-8') from None
    return folded


def is_kernel_name(folded):
    """Ядерное ли имя (на вход — casefold-форма: `KERNEL_X` и `Kernel_x` уже приведены)."""
    return folded.startswith(KERNEL_PREFIX)


#: Значение хранилища (машины), а не дерева (вердикт архитектора по вопросу 4 отчёта 1.14): детям-процессам видно
#: физикой общего сегмента, волной зеркала и слепком контейнеру не едет — у контейнера своё хранилище и свои факты.
LOCAL_PREFIX = 'local_'
KERNEL_LOCAL_PREFIX = KERNEL_PREFIX + LOCAL_PREFIX


def is_store_local_name(name):
    """Имя значения хранилища: `local_…` или ядерное `kernel_local_…` (регистронезависимо)."""
    folded = name.casefold()
    return folded.startswith(LOCAL_PREFIX) or folded.startswith(KERNEL_LOCAL_PREFIX)


def _check_scalar(value, where):
    kind = type(value)
    if kind is int:
        if not -INT_LIMIT <= value <= INT_LIMIT:
            raise GlobalVariableValueError(f'{where}: целое вне диапазона ±2^1024')
    elif kind is str:
        if len(value) > STRING_MAX:
            raise GlobalVariableValueError(f'{where}: строка длиннее 2^16 символов ({len(value)})')
    elif kind is decimal.Decimal:
        sign, digits, exponent = value.as_tuple()
        if len(digits) > DECIMAL_DIGITS_MAX:
            raise GlobalVariableValueError(f'{where}: мантисса Decimal длиннее {DECIMAL_DIGITS_MAX} знаков ({len(digits)})')
        if isinstance(exponent, int) and len(str(abs(exponent))) > DECIMAL_EXPONENT_DIGITS_MAX:
            raise GlobalVariableValueError(f'{where}: экспонента Decimal длиннее {DECIMAL_EXPONENT_DIGITS_MAX} знаков')
    elif kind not in _SCALARS:
        raise GlobalVariableValueError(f'{where}: тип {kind.__name__} вне набора значений глобальных переменных')


def validate_value(value):
    """Проверить значение по концепту 040; вернуть его же. Нарушение — `GlobalVariableValueError` с причиной."""
    kind = type(value)
    if kind in _COLLECTIONS:
        if len(value) > COLLECTION_MAX:
            raise GlobalVariableValueError(f'коллекция больше 2^16 элементов ({len(value)})')
        if kind is dict:
            for key, item in value.items():
                if type(key) not in _SCALARS:
                    raise GlobalVariableValueError(f'ключ словаря типа {type(key).__name__}: вложенных коллекций нет')
                _check_scalar(key, 'ключ словаря')
                if type(item) in _COLLECTIONS:
                    raise GlobalVariableValueError(f'значение по ключу {key!r} — коллекция: вложенных коллекций нет')
                _check_scalar(item, f'значение по ключу {key!r}')
        else:
            for index, item in enumerate(value):
                if type(item) in _COLLECTIONS:
                    raise GlobalVariableValueError(f'элемент [{index}] — коллекция: вложенных коллекций нет')
                _check_scalar(item, f'элемент [{index}]')
        return value
    _check_scalar(value, 'значение')
    return value
