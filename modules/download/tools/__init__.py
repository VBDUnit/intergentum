# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля скачивания (арх §7) — по родам: в файл (`download`, `download_async`), в ответ (`download_inline`),
сведения (`get_info` и пятёрка `get_*`). `all_tools(settings)` собирает пары «дескриптор, тело» для регистрации в
`main.py` и для воскрешения после снимка (`snapshot.py`)."""


def all_tools(settings):
    from modules.download.tools import download, info, inline
    return list(download.tools(settings)) + list(inline.tools(settings)) + list(info.tools(settings))
