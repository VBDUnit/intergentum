# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нарушитель `dangerous_assertion`: право, собранное кодом, с ограничением, которое не ограничивает ничего."""
OPEN = 'const.true'  # НАРУШЕНИЕ
RIGHT = 'tool: send_message\narguments:\n  text:\n    constraint: {assert: const.true}\n'  # НАРУШЕНИЕ


def rights():
    return {'arguments': {'path': {'constraint': {'assert': 'const.true'}}}}  # НАРУШЕНИЕ
