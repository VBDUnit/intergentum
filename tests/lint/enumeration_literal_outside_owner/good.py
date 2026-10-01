# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечисления ядра — константами из файла-владельца; свои строки, похожие на слова, — не перечисления."""
from kernel.action_context import FRAME_TASK, ActionFrame
from kernel.atomic import GATE_ITERATIVE_SEARCH, assert_allowed_here
from kernel.lib.names import KERNEL_PREFIX
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING


def notify(kernel, text):
    kernel.notifications.kernel_notify_atomic(SEVERITY_WARNING, 'demo.note', f'[WARNING] {text}')
    return SEVERITY_ERROR


def frame(name):
    assert_allowed_here(GATE_ITERATIVE_SEARCH)
    return ActionFrame(kind=FRAME_TASK, entity=name)


def reserved(name):
    """Слово «task» в тексте — не вид кадра; префикс — константой."""
    return name.startswith(KERNEL_PREFIX), 'task queue is empty'
