# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имя акта — из публичного объявления, вызов — через менеджер актов."""
from kernel.acts import names as act_names


def now(kernel):
    return kernel.acts.kernel_get_act_atomic(act_names.WALL_CLOCK_ACT_NAME).run().value
