# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Импорты — статические, по имени в тексте программы."""
import dataclasses

from kernel.lib import wildcards


def matches(pattern, text):
    return dataclasses.is_dataclass(pattern), wildcards.matches(pattern, text)
