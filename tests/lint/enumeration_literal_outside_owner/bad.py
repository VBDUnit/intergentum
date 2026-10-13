# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Литералы перечислений ядра вне файла-владельца: уровень оповещения, вид кадра, вид гейта, префикс ядра."""
from kernel.action_context import ActionFrame
from kernel.atomic import assert_allowed_here


def notify(kernel, text):
    kernel.notifications.kernel_notify_atomic('WARNING', 'demo.note', text)  # НАРУШЕНИЕ
    level = 'ERROR'  # НАРУШЕНИЕ
    return level


def frame(name):
    assert_allowed_here('iterative_search')  # НАРУШЕНИЕ
    return ActionFrame(kind='task', entity=name)  # НАРУШЕНИЕ


def reserved(name):
    return name.startswith('kernel_')  # НАРУШЕНИЕ


def reaction(settings):
    """Реакция настройки литералом вместо константы владельца (ТЗ 1.15ж, пакет 4.9: S-11)."""
    return settings.block_corrupted_reaction == 'raise'  # НАРУШЕНИЕ
