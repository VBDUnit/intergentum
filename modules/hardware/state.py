# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живые ресурсы одного экземпляра модуля."""

CTX = None
SETTINGS = None
SESSION = None
TEXTS = {}
SKILL_ROOT = None
SUBSCRIPTION = None


def reset():
    global CTX, SETTINGS, SESSION, TEXTS, SKILL_ROOT, SUBSCRIPTION
    CTX = SETTINGS = SESSION = SKILL_ROOT = SUBSCRIPTION = None
    TEXTS = {}
