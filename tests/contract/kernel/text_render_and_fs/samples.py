# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела затенений для тестов захода 1.12: функции уровня модуля без замыканий (гейт тел актов).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts.results import LocalTime

#: Вызовы затенённых тел — общий журнал теста; чистится в `setUp`.
CALLS = []


def fixed_local_time():
    """Местное время теста: вторник 2026-10-06 14:30:05.25, UTC+3."""
    CALLS.append('sys.time.local')
    return LocalTime(2026, 10, 6, 14, 30, 5, 250000, 3 * 3600)


#: Домашний каталог теста для затенения `sys.env.get` (ставит тест).
HOME = {'path': None}


def home_env(name):
    """`sys.env.get` теста: домашний каталог — из `HOME`, остальное окружение пусто."""
    CALLS.append(f'sys.env.get:{name}')
    return HOME['path'] if name in ('HOME', 'USERPROFILE') else None
