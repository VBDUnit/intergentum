# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульт по регламенту: методы с постфиксом, _async ровно у async def, приватное без постфикса."""
from kernel.modules import remote_control


@remote_control
class Action:
    def __init__(self, sink):
        self._sink = sink

    async def run_tool_async(self, name, arguments):
        return self._helper(name, arguments)

    def zone_atomic(self):
        return 'room'

    def _helper(self, name, arguments):
        return name, arguments


class NotARemote:
    def press(self):
        return None
