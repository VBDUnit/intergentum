# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акты модуля `net` (арх net §10): паспорта собираются по доменам. Регистрирует `main.py`.

Домен — пакет `acts/<домен>/` (`core.py` — ресурсы и ввод-вывод, `bodies.py` — тела актов, `passports.py` —
`PASSPORTS`) или одиночный модуль с `PASSPORTS` в конце (справочные и служебные). Новый домен — строка в `DOMAINS`
(`modules/net/DEVELOPING.md`). Имена актов уникальны — повтор ловится при импорте, а не при регистрации."""
from kernel.acts import ASYNC
from modules.net.acts import local, service
from modules.net.acts.client import passports as client
from modules.net.acts.server import passports as server
from modules.net.acts.tcp import passports as tcp
from modules.net.acts.ws import passports as ws

#: Домены в порядке регистрации (снимаются в обратном).
DOMAINS = (server, client, tcp, ws, local, service)
ACTS = tuple(passport for domain in DOMAINS for passport in domain.PASSPORTS)
SYNC_CLASS = ASYNC
RELEASE_ACT = service.RELEASE_ACT
STATUS_ACT = service.STATUS_ACT
PORT_CHECK_ACT = service.PORT_CHECK_ACT


def _unique(passports):
    seen = set()
    for passport in passports:
        if passport['name'] in seen:
            raise ValueError(f'акт «{passport["name"]}» объявлен двумя доменами')
        seen.add(passport['name'])
    return passports


_unique(ACTS)
