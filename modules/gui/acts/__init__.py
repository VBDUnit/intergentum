# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов модуля gui (арх gui §10): один свой акт — открыть браузер; транспорт — акты модуля `net`, не свои.
Регистрирует `main.py`."""
from kernel.acts import SYNC, ActArgument
from modules.gui.acts import browser

ACTS = (
    ('gui.browser.open', browser.open_url, ('local', 'process'), (ActArgument('url'),), SYNC,
     'открыть системный браузер по адресу → открылся ли'),
)
