# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт `gui.browser.open` (арх gui §10): открыть системный браузер по адресу — опыт первого знакомства с интерфейсом.

stdlib `webbrowser` кроссплатформен сам (под капотом — startfile / open / xdg-open), своих ветвлений по ОС нет.
Браузера нет (сервер без рабочего стола) — ответ мира, не поломка: `False`, решает вызывающий."""
import webbrowser


def open_url(url):
    try:
        return bool(webbrowser.open(url))
    except webbrowser.Error:
        return False
