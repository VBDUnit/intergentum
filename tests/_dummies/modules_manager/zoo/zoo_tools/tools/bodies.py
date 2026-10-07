# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела тулов: внешний зовёт акты модуля и ядра; слепой — не внешний — пробует акт и получает отказ."""
from modules.zoo_tools import state

DOUBLE_HOST = {'ru': 'удвоить и подписать хостом', 'en': 'double and sign with host'}
BLIND = {'ru': 'слепой тул', 'en': 'blind tool'}
ARGUMENT_X = {'ru': 'число', 'en': 'number'}


async def double_host(x):
    ctx = state.CTX
    doubled = ctx.kernel_get_act_atomic('zoo.acts.double').run(x).value
    host = ctx.kernel_get_act_atomic('sys.hostname').run().value
    return f'{doubled}@{host}'


async def blind(x):
    return state.CTX.kernel_get_act_atomic('zoo.acts.double').run(x).value
