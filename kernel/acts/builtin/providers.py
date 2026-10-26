# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поставщики встроенных доменов ядра (041_builtin): менеджер актов обходит их в `_start()`, доменов не зная.

`ActSpec` — паспорт встроенного акта для регистрации тем же API с идентичностью «ядро». Имена актов — в
`kernel/acts/names.py` (одно публичное объявление для тел и ядра; вердикт по A-04 второго ревью).
"""
import collections
import importlib

from kernel.acts.builtin import block as block_domain
from kernel.acts.builtin import environment as environment_domain
from kernel.acts.builtin import fs as fs_domain
from kernel.acts.builtin import proc as proc_domain
from kernel.acts.builtin import protected as protected_domain
from kernel.acts.builtin import stdio as stdio_domain
from kernel.acts.builtin import sys as sys_domain
from kernel.acts.builtin import watch as watch_domain

ActSpec = collections.namedtuple('ActSpec', 'name body categories arguments sync description kind visibility wrapper',
                                 defaults=(None,))

#: Домен `global.var.*`: папка названа каноном `global` — ключевое слово Python, прямой импорт не пишется.
global_domain = importlib.import_module('kernel.acts.builtin.global')

#: Поставщики по порядку регистрации: `sys.*` первым — на нём стоят замер и энтропия. У каждого — функция
#: `ACTS(kernel)`: паспорта актов; ядро передаётся ради обёрток обёрнутых актов (внутренняя среда; тела его не видят).
PROVIDERS = (sys_domain, fs_domain, block_domain, protected_domain, watch_domain, global_domain, proc_domain,
             stdio_domain, environment_domain)
