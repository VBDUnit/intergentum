# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульты не по регламенту: метод без постфикса, _async не async def, async без _async, сериализация, класс ядра."""
from kernel.modules import remote_control


@remote_control
class Action:
    def press(self):  # НАРУШЕНИЕ
        return None

    def run_tool_async(self, name):  # НАРУШЕНИЕ
        return name

    async def look_atomic(self):  # НАРУШЕНИЕ
        return None

    def __reduce__(self):  # НАРУШЕНИЕ
        return (Action, ())


@remote_control
class Borrowed(KernelSubsystem):  # НАРУШЕНИЕ
    def ping_atomic(self):
        return None
