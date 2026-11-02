# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Соблюдатель `dangerous_assertion`: настоящие ограничения; похожие имена — не опасное утверждение."""
RIGHT = """tool: send_message
arguments:
  text:
    constraint: {assert: str.length_in_range, params: {min: 1, max: 1992}}
"""
SIMILAR = ('const.trueish', 'xconst.true', 'const.false')


def rights():
    # Комментарий с const.true — не литерал права, линтер его не видит.
    return {'arguments': {'role': {'constraint': {'assert': 'roles.depth_in_range', 'params': {'min': 0, 'max': 0}}}}}
