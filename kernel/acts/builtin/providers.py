# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поставщики встроенных доменов ядра (041_builtin): менеджер актов обходит их в `_start()`, доменов не зная.

`ActSpec` — паспорт встроенного акта для регистрации тем же API с идентичностью «ядро». Имена актов, которые
ядро использует для собственной механики (тики сторожа честности, энтропия зерна и талонов), названы здесь,
а не в менеджере: менеджер знает «акт времени» и «акт случайности» только через этот модуль.
"""
import collections
import importlib

from kernel.acts.builtin import block as block_domain
from kernel.acts.builtin import fs as fs_domain
from kernel.acts.builtin import sys as sys_domain

ActSpec = collections.namedtuple('ActSpec', 'name body categories arguments sync description kind visibility wrapper',
                                 defaults=(None,))

#: Домен `global.var.*`: папка названа каноном `global` — ключевое слово Python, прямой импорт не пишется.
global_domain = importlib.import_module('kernel.acts.builtin.global')

#: Поставщики по порядку регистрации: `sys.*` первым — на нём стоят замер и энтропия. У каждого — функция
#: `ACTS(kernel)`: паспорта актов; ядро передаётся ради обёрток обёрнутых актов (внутренняя среда; тела его не видят).
PROVIDERS = (sys_domain, fs_domain, block_domain, global_domain)
#: Акт монотонных тиков — им сторож честности замеряет атомарные акты; сам не замеряется.
CLOCK_ACT_NAME = sys_domain.CLOCK_ACT_NAME
#: Акт случайных байт — зерно генератора ядра (один раз за жизнь процесса).
ENTROPY_ACT_NAME = sys_domain.ENTROPY_ACT_NAME
WALL_CLOCK_ACT_NAME = sys_domain.WALL_CLOCK_ACT_NAME
LOCAL_TIME_ACT_NAME = sys_domain.LOCAL_TIME_ACT_NAME
PID_ACT_NAME = sys_domain.PID_ACT_NAME
