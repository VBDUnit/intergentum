# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентичность — одной функцией ядра."""
from kernel.action_context import KERNEL_IDENTITY, current_identity, current_module


def owner_atomic():
    return current_identity()


def is_kernel_atomic():
    return current_identity() == KERNEL_IDENTITY or current_module() is None
