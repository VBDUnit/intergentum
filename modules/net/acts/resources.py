# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр живых ресурсов модуля в карантине его актов (арх net §10 «Владение ресурсами»): слушатели, соединения,
потоки ответов — объекты с владельцем. Видят его только тела актов `net` (навык `acts` §8): обёртки и код модуля в
карантин не ходят.

Владелец ресурса — исполнение тула, открывшее его (id активности и номер исполнения), иначе модуль вызывающего; конец исполнения или
выгрузка модуля-владельца — приватный акт `net.resources.release` закрывает его ресурсы. Талоны таких ресурсов не
гасятся: погасить чужой талон тело приватного акта не может (карантин приватного тела выдаёт талоны от имени
владельца — `041` §5); ресурс закрыт, и предъявивший его талон получает «закрыто» — ответ мира, как у сокета,
закрытого собеседником."""
from kernel.acts.errors import ActRefusedError, TalonError
from modules.net.acts.client.core import Pool
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

#: Ключ реестра в карантине модуля.
HUB_KEY = 'net.hub'

OWNER_EXECUTION = 'execution'
OWNER_MODULE = 'module'
OWNER_ALL = 'all'


class GoneTalonError(TalonError, ActRefusedError):
    """Талон неизвестен или погашен (сессия завершена, слушатель закрыт потребителем): для вызывающего — `TalonError`,
    для воронки ошибок — отказ по делу, а не поломка модуля `net` (вызывающий предъявил погашенное)."""


def lookup(quarantine, talon):
    """Объект по талону вызывающего; неизвестный или погашенный — `GoneTalonError`."""
    try:
        return quarantine.by_talon(talon)
    except TalonError as error:
        raise GoneTalonError(*error.args) from None


class Hub:
    """Общий для всех тел реестр: ресурсы по id, счётчики на весь модуль (потолок входящих соединений — общий), пул
    простаивающих соединений клиента (общий: соединение к хосту годно любому потребителю)."""

    def __init__(self):
        self.resources = ConcurrentDict('net.resources')
        self.connections = Atomic(0)
        self.pool = Pool()
        self._ids = Atomic(0)

    def next_id(self, kind):
        return f'{kind}-{self._ids.increment()}'

    def add(self, resource):
        self.resources.set(resource.id, resource)
        return resource

    def remove(self, resource):
        self.resources.try_remove(resource.id)

    def owned_by(self, owner_kind, owner):
        """Ресурсы владельца: по исполнению, по модулю или все."""
        out = []
        for _key, resource in self.resources.snapshot():
            if owner_kind == OWNER_ALL or (owner_kind == OWNER_EXECUTION and resource.owner_execution is not None
                                            and str(resource.owner_execution[1]) == owner) or (
                    owner_kind == OWNER_MODULE and resource.owner_module == owner and resource.owner_execution is None):
                out.append(resource)
        return out


def hub(quarantine):
    """Реестр модуля из карантина (заводится при первом обращении)."""
    return quarantine.get_or_add(HUB_KEY, Hub)
