# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов мирового лока (ТЗ 1.15 §2.2, §3 1.15а; записка `design_snapshots_and_world_lock.md` §1).

Все служебные сообщения лока — волны рассылки с типами `world_lock.*` (записка §1.1): собеседник `Peer` по ту
сторону канала в памяти изображает дочерний мир (или родителя — на канале вверх), шлёт и читает те же волны, что ходят
между настоящими процессами. Короткие таймауты лока — чтобы протухание и самоотпуск проверялись за доли секунды;
инвариант реестра таймаутов (`self_release > grant_deadline + ack_deadline + expiry_margin`) при этом соблюдён.
"""
import os

from kernel.world_lock import (WAVE_DO, WAVE_DONE, WAVE_EXPIRED, WAVE_FREEZE, WAVE_FROZEN, WAVE_GRANT, WAVE_RELEASE,
                               WAVE_REQUEST, WAVE_THAW, WAVE_THAWED, WAVE_WITHDRAW)
from tests.contract.kernel.process_rooms._support import (DEADLINE, ChannelsAsyncContractCase, ChannelsContractCase,
                                                          Peer, Wave, as_module, wait_until, wait_until_async)

__all__ = ('LOCK_SETTINGS', 'WorldLockContractCase', 'WorldLockAsyncContractCase', 'Peer', 'Wave', 'DEADLINE',
           'as_module', 'wait_until', 'wait_until_async', 'wave', 'token_bytes', 'WAVE_REQUEST', 'WAVE_GRANT',
           'WAVE_RELEASE', 'WAVE_FREEZE', 'WAVE_FROZEN', 'WAVE_DO', 'WAVE_DONE', 'WAVE_THAW', 'WAVE_THAWED',
           'WAVE_EXPIRED', 'WAVE_WITHDRAW', 'QUEUE_TIMEOUT')

#: Реестр таймаутов лока для тестов: протухание и самоотпуск — за доли секунды; инвариант: 1.0 > 0.2 + 0.3 + 0.1.
LOCK_SETTINGS = dict(world_lock_grant_deadline=0.2, world_lock_expiry_margin=0.1, world_lock_ack_deadline=0.3,
                     world_lock_self_release=1.0)


#: Ожидание гранта в очереди в тестах, где очередь не испытывается (§1 п.30: параметр обязателен).
QUEUE_TIMEOUT = 5.0


def token_bytes():
    return os.urandom(16)


def wave(kind, **payload):
    """Волна лока от собеседника: номер случайный, нагрузка — словарь значений 078."""
    return Wave(os.urandom(16), kind, payload)


class _WorldLockMixin:
    def make_lock_kernel(self, uplink=None, **overrides):
        values = dict(LOCK_SETTINGS)
        values.update(overrides)
        return self.make_channels_kernel(uplink=uplink, **values)

    @staticmethod
    def payload_of(unit):
        return unit.value.payload

    @staticmethod
    def _matches(kind, token):
        def predicate(unit):
            return Peer.is_wave(unit, kind) and (token is None or unit.value.payload.get('token') == token)
        return predicate

    def wave_from(self, peer, kind, seconds=DEADLINE, token=None):
        """Следующая волна типа `kind` (и токена `token`, если задан) у собеседника — синхронное чтение конечной
        точки — или `None`. Волны лока видят все миры: грант чужому просителю тоже прилетает, его отфильтровывает токен."""
        return peer.next_unit(self._matches(kind, token), seconds)

    async def wave_from_async(self, peer, kind, seconds=DEADLINE, token=None):
        return await peer.next_unit_async(self._matches(kind, token), seconds)


class WorldLockContractCase(_WorldLockMixin, ChannelsContractCase):
    pass


class WorldLockAsyncContractCase(_WorldLockMixin, ChannelsAsyncContractCase):
    pass
