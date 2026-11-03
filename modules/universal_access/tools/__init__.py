# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля (арх §7): `all_tools(settings)` — пары «дескриптор, тело» для регистрации в `main.py` и для
воскрешения после снимка (`snapshot.py`)."""


def all_tools(settings):
    from modules.universal_access.tools import access
    return list(access.tools(settings))
