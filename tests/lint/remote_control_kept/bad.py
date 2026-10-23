# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульт, полученный параметром, сохраняется дольше вызова: в поле, в словарь состояния, в глобальную."""
from kernel.modules import RemoteControl

KEPT = None
STORE = {}


class Holder:
    def take(self, action: RemoteControl):
        self.action = action  # НАРУШЕНИЕ


def remember(action: RemoteControl):
    global KEPT
    STORE['last'] = action  # НАРУШЕНИЕ
    KEPT = action  # НАРУШЕНИЕ
