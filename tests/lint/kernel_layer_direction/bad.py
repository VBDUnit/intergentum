# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер мультимодального контента тянет движок правил — снизу вверх по слоям."""
from kernel.rules.engine import RuleEngine  # НАРУШЕНИЕ
import kernel.rules  # НАРУШЕНИЕ
from kernel import rules  # НАРУШЕНИЕ


def check(tree):
    return RuleEngine, kernel.rules, rules
