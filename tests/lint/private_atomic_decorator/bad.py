# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приватная функция с постфиксом атомарности без декоратора: имя обещает замок, которого никто не берёт."""
from kernel.atomic import atomic_operation


class Manager:
    def _touch_registry_atomic(self):  # НАРУШЕНИЕ
        return None

    @atomic_operation('demo.drain')
    def _drain_world_long_atomic(self):  # НАРУШЕНИЕ
        return None


def _helper_atomic():  # НАРУШЕНИЕ
    return None
