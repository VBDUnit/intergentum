# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глобальные переменные — только актами: обёртка ядра зовёт акт, к сегменту не прикасается."""


def read_counter(acts):
    return acts.kernel_get_act_atomic('global.var.get').run('counter').value
