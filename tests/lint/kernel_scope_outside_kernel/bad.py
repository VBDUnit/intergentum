# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль действует от имени ядра — подмена идентичности (арх 041 §5)."""
from kernel.action_context import acting_as_kernel_scope  # НАРУШЕНИЕ


def impersonate(act):
    with acting_as_kernel_scope('rooms.remote_body'):  # НАРУШЕНИЕ
        return act.run()
