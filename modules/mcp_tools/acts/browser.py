# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт `mcp_tools.browser.open` (вопрос В8): открыть системный браузер со ссылкой входа OAuth — систему часто
запускают на своей машине, и человеку не нужно копировать ссылку из оповещения.

stdlib `webbrowser` кроссплатформен сам (startfile / open / xdg-open). На Linux без рабочего стола (нет `DISPLAY` и
`WAYLAND_DISPLAY`) браузер не открывается: `webbrowser` там нашёл бы текстовый браузер и занял бы им терминал
процесса. Браузера нет — ответ мира, не поломка: `False`, ссылка всё равно ушла оповещением.

Такой же акт есть у модуля gui (`gui.browser.open`), но модуль MCP работает и без gui; общий акт ядра
`sys.browser.open` — вопрос архитектору."""
import os
import sys
import webbrowser


def open_url(url):
    if sys.platform.startswith('linux') and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        return False
    try:
        return bool(webbrowser.open(url))
    except webbrowser.Error:
        return False
