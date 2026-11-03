# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля поиска (арх §7): `all_tools(settings)` — пары «дескриптор, тело» для регистрации в `main.py` и для
воскрешения после снимка (`snapshot.py`)."""


def all_tools(settings):
    from modules.search.tools import web_search
    return [(descriptor(settings), body) for descriptor, body in web_search.TOOLS]
