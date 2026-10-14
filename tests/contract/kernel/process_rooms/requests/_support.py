# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов слоя запросов (ТЗ 1.15е §3).

Второго ядра в процессе нет: собеседник `Peer` по ту сторону канала в памяти изображает дочерний мир (канал вниз)
или родителя (канал вверх) — видит объекты `WorldRequest` / `WorldReply` / `SubtreeReport` единицами и отвечает ими
руками. Идентичности изображаемых миров — кортежи той же формы, что у настоящих (сегмент, pid корня, жетон, pid).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""

from kernel.channels.kinds import (REPORT_ATTACHED, SCOPE_TREE, SCOPE_WORLD, SubtreeReport, WorldReply,
                                   WorldRequest)
from kernel.transport import KIND_OBJECT
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (DEADLINE, PROTOCOL_NATIVE, ChannelsAsyncContractCase,
                                                          ChannelsContractCase, Peer, as_module, wait_until,
                                                          wait_until_async)
from tests.contract.kernel.world_lock._support import LOCK_SETTINGS

__all__ = ('REQUEST_SETTINGS', 'RequestsContractCase', 'RequestsAsyncContractCase', 'Peer', 'DEADLINE',
           'PROTOCOL_NATIVE', 'as_module', 'wait_until', 'wait_until_async', 'identity', 'request', 'reply_to',
           'report', 'is_request', 'is_reply', 'is_report', 'SCOPE_TREE', 'SCOPE_WORLD', 'SHORT')

#: Настройки запросов для тестов: дедлайн по умолчанию короткий, но инвариант соблюдён (1.5 > 1.0 + 0.3).
REQUEST_SETTINGS = dict(LOCK_SETTINGS, request_deadline=1.5)
#: Короткий дедлайн «не дождались»: заметно меньше дедлайна теста, заметно больше кванта каналов.
SHORT = 0.3


def identity(pid, root=1):
    """Идентичность изображаемого мира: той же формы, что у настоящих (сегмент, pid корня, жетон старта, pid)."""
    return ('segment-test', root, 1992, pid)


def request(kind, *, scope=SCOPE_TREE, target=None, payload=None, initiator=identity(101), deadline=1.0, reply=True,
            request_id=None):
    """Запрос от собеседника: номер случайный, инициатор — изображаемый мир."""
    return WorldRequest(request_id or token_bytes(), initiator, scope, target, kind, payload, deadline, reply)


def reply_to(req, world, *, result=None, error=None, forwarded=0):
    """Ответ изображаемого мира `world` на запрос `req`."""
    return WorldReply(req.request_id, req.initiator, world, forwarded, result, error)


def report(world, worlds=None, event=REPORT_ATTACHED, same_machine=None):
    return SubtreeReport(world, tuple(worlds) if worlds is not None else (world,), event, same_machine)


def is_request(unit, kind=None):
    return (unit.kind == KIND_OBJECT and isinstance(unit.value, WorldRequest)
            and (kind is None or unit.value.kind == kind))


def is_reply(unit, request_id=None):
    return (unit.kind == KIND_OBJECT and isinstance(unit.value, WorldReply)
            and (request_id is None or unit.value.request_id == request_id))


def is_report(unit, event=None):
    return (unit.kind == KIND_OBJECT and isinstance(unit.value, SubtreeReport)
            and (event is None or unit.value.event == event))


class _RequestsMixin:
    def make_requests_kernel(self, uplink=None, **overrides):
        values = dict(REQUEST_SETTINGS)
        values.update(overrides)
        return self.make_channels_kernel(uplink=uplink, **values)

    @staticmethod
    def with_kind(predicate, kind=None, **extra):
        def check(unit):
            return predicate(unit, kind) if kind is not None else predicate(unit)
        return check


class RequestsContractCase(_RequestsMixin, ChannelsContractCase):
    pass


class RequestsAsyncContractCase(_RequestsMixin, ChannelsAsyncContractCase):
    pass
