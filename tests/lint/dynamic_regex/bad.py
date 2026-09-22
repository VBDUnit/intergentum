# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шаблон не из кода: такой регекс идёт в TyphonRegex."""
import re


def find_non_atomic(pattern, text):
    return re.search(pattern, text)  # НАРУШЕНИЕ
