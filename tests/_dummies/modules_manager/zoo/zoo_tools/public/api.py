# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции ленивого модуля: попытки писать чужую мету и ядерную глобальную переменную."""
from kernel.entities.meta import AREA_LOCAL, AREA_SEMILOCAL
from modules.zoo_tools import state


def steal_semilocal(activity_id, value):
    state.CTX.kernel_get_activity_meta_atomic(activity_id).set(AREA_SEMILOCAL, 'zoo_acts.mark', value)
    return None


def peek(activity_id):
    meta = state.CTX.kernel_get_activity_meta_atomic(activity_id)
    return (meta.get(AREA_SEMILOCAL, 'zoo_acts.mark'), meta.try_get(AREA_LOCAL, 'zoo_acts.secret'))


def write_own_local(activity_id, value):
    state.CTX.kernel_get_activity_meta_atomic(activity_id).set(AREA_LOCAL, 'zoo_acts.secret', value)
    return None


def touch_kernel_global(name, value):
    state.CTX.kernel_global_set_atomic(name, value)
    return None
