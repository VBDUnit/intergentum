# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов модуля (вопрос В8): один свой акт — открыть браузер со ссылкой входа OAuth. Транспорт к серверам —
акты ядра и `net`, не свои. Регистрирует `main.py`."""
from kernel.acts import SYNC, ActArgument
from modules.mcp_tools.acts import browser

BROWSER_OPEN = 'mcp_tools.browser.open'

ACTS = (
    (BROWSER_OPEN, browser.open_url, ('local', 'process'), (ActArgument('url'),), SYNC,
     'открыть системный браузер по адресу (вход OAuth) → открылся ли'),
)
