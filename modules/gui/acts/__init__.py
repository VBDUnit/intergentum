# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов GUI. Транспорт сервера GUI по-прежнему предоставляет net."""
from kernel.acts import ASYNC, PRIVATE, PUBLIC, SYNC, ActArgument
from modules.gui.acts import browser, input_probe

ACTS = (
    ('gui.browser.open', browser.open_url, ('local', 'process'), (ActArgument('url'),), SYNC,
     'открыть системный браузер по адресу → открылся ли', PUBLIC),
    ('gui.input.probe', input_probe.probe, ('network', 'external'), (), ASYNC,
     'проверить приветствие местного источника ввода без входа в сеанс → статус и версии', PRIVATE),
)
