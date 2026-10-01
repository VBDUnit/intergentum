# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Своя копия вывода идентичности вместо current_identity()."""
from kernel.action_context import current_module

KERNEL_OWNER = 'kernel'


def owner_atomic():
    return current_module() or KERNEL_OWNER  # НАРУШЕНИЕ


def source_atomic(name):
    return name or 'kernel'  # НАРУШЕНИЕ
