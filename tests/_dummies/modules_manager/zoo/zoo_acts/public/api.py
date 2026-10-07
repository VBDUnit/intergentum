# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции аккуратного модуля: импульс события, полулокальная мета своей идентичностью."""
import dataclasses

from kernel.entities.meta import AREA_LOCAL, AREA_SEMILOCAL
from kernel.events import EventPayload
from modules.zoo_acts import state


@dataclasses.dataclass(frozen=True, slots=True)
class PulsePayload(EventPayload):
    value: int = 0


def emit_pulse(value):
    return state.CTX.kernel_emit_atomic('zoo_acts_pulse_atomic', PulsePayload(value=value))


def write_mark(activity_id, value):
    meta = state.CTX.kernel_get_activity_meta_atomic(activity_id)
    meta.set(AREA_SEMILOCAL, 'zoo_acts.mark', value)
    meta.set(AREA_LOCAL, 'zoo_acts.secret', value)
    return None


def read_marks(activity_id):
    meta = state.CTX.kernel_get_activity_meta_atomic(activity_id)
    return (meta.get(AREA_SEMILOCAL, 'zoo_acts.mark'), meta.get(AREA_LOCAL, 'zoo_acts.secret'))
