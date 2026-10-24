# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорт акта `net` — запись, по которой `main.py` регистрирует акт (арх net §10). Каждый домен держит свои паспорта
в `acts/<домен>/passports.py` (одиночные модули — в конце своего файла) кортежем `PASSPORTS`; `acts/__init__.py`
собирает их по списку доменов (`modules/net/DEVELOPING.md`).

Все акты асинхронные: сеть и диск — ввод-вывод. Категории — (`network`, `external`); служебные и справочные —
(`network`, `local`). Заголовки — секретный аргумент (могут нести токены)."""
from kernel.acts.model import KIND_BARE, KIND_WRAPPED, PUBLIC

EXTERNAL = ('network', 'external')
LOCAL = ('network', 'local')


def act(name, body, arguments, description, *, categories=EXTERNAL, wrapper=None, visibility=PUBLIC):
    return {'name': name, 'body': body, 'arguments': arguments, 'description': description, 'categories': categories,
            'kind': KIND_WRAPPED if wrapper is not None else KIND_BARE, 'wrapper': wrapper, 'visibility': visibility}
