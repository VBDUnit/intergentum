# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля `net` (навык `modules`: модули связаны только ими).

`net_chrome_version` — версия Chrome, которым представляется соединение «как Chrome» (решение владельца 10.11 В1:
одна правда о версии). Потребитель (`download`) ставит её в `User-Agent` и `sec-ch-ua`: сайты сличают заголовки с
отпечатком соединения, и правда одна — профиль, который реально уходит в сеть."""
import re

from kernel.modules import FUNCTION_ATOMIC
from modules.net.lib import chromewire

_VERSION = re.compile(r'chrome-(\d+)-')


def net_chrome_version():
    """Основная версия Chrome профиля соединения (`chrome-156-windows` → 156)."""
    found = _VERSION.match(chromewire.PROFILE_CHROME.name)
    if found is None:
        raise ValueError(f'имя профиля chromewire без версии Chrome: {chromewire.PROFILE_CHROME.name!r}')
    return int(found.group(1))


FUNCTIONS = (
    ('net_chrome_version', net_chrome_version, FUNCTION_ATOMIC,
     'Основная версия Chrome соединения «как Chrome» (целое; для User-Agent и sec-ch-ua потребителя).'),
)
