# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""re — только для статичного шаблона, написанного здесь же."""
import re


def find_non_atomic(text):
    return re.search(r'^[a-z_][a-z0-9_]*$', text)
