# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов мирового лока (ТЗ 1.15 §2.2, §3 1.15а; ТЗ 1.15е §2.7, §3 п.5).

С 1.15е служебные сообщения лока — запросы и ответы слоя запросов (`WorldRequest` / `WorldReply`), не волны.
Собеседник `Peer` по ту сторону канала в памяти изображает дочерний мир (или родителя — на канале вверх). Чтобы
тесты лока читались как прежде («замри» → «залочился» → «делай X» → «сделано» → «отомри» → «разлочился»), опора
говорит теми же словами: `wave(kind, **payload)` строит запрос (от собеседника) либо ответ на запрос ядра того же
такта; `wave_from(peer, kind)` находит запрос ядра либо ответ ядра на запрос собеседника и отдаёт его с `payload` как
у волны. Имена `WAVE_*` оставлены ради читаемости тестов: это виды тактов лока, не волны рассылки.
Короткие таймауты лока — чтобы протухание и самоотпуск проверялись за доли секунды; инвариант реестра таймаутов
(`self_release > grant_deadline + ack_deadline + expiry_margin`) при этом соблюдён.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.channels.kinds import SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD, WorldReply, WorldRequest
from kernel.transport import KIND_OBJECT
from kernel.world_lock import (KIND_DO, KIND_EXPIRED, KIND_FREEZE, KIND_RELEASE, KIND_REQUEST, KIND_THAW,
                               KIND_WITHDRAW)
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (DEADLINE, ChannelsAsyncContractCase, ChannelsContractCase,
                                                          Peer, Wave, as_module, wait_until, wait_until_async)

__all__ = ('LOCK_SETTINGS', 'WorldLockContractCase', 'WorldLockAsyncContractCase', 'Peer', 'Wave', 'DEADLINE',
           'as_module', 'wait_until', 'wait_until_async', 'wave', 'token_bytes', 'is_lock_request', 'register_kernel', 'WAVE_REQUEST',
           'WAVE_GRANT', 'WAVE_RELEASE', 'WAVE_FREEZE', 'WAVE_FROZEN', 'WAVE_DO', 'WAVE_DONE', 'WAVE_THAW',
           'WAVE_THAWED', 'WAVE_EXPIRED', 'WAVE_WITHDRAW', 'QUEUE_TIMEOUT')

#: Реестр таймаутов лока для тестов: протухание и самоотпуск — за доли секунды; инвариант: 1.0 > 0.2 + 0.3 + 0.1.
LOCK_SETTINGS = dict(world_lock_grant_deadline=0.2, world_lock_expiry_margin=0.1, world_lock_ack_deadline=0.3,
                     world_lock_self_release=1.0)

#: Ожидание гранта в очереди в тестах, где очередь не испытывается (§1 п.30: параметр обязателен).
QUEUE_TIMEOUT = 5.0

# Такты лока словами тестов: запросы ядра/собеседника и ответы на них.
WAVE_REQUEST, WAVE_RELEASE, WAVE_WITHDRAW = KIND_REQUEST, KIND_RELEASE, KIND_WITHDRAW
WAVE_FREEZE, WAVE_DO, WAVE_THAW, WAVE_EXPIRED = KIND_FREEZE, KIND_DO, KIND_THAW, KIND_EXPIRED
WAVE_FROZEN, WAVE_DONE, WAVE_THAWED, WAVE_GRANT = 'frozen', 'done', 'thawed', 'grant'
#: Ответ какого такта изображает «волна»-ответ.
REPLY_OF = {WAVE_FROZEN: KIND_FREEZE, WAVE_DONE: KIND_DO, WAVE_THAWED: KIND_THAW, WAVE_GRANT: KIND_REQUEST}
TREE_KINDS = (KIND_FREEZE, KIND_DO, KIND_THAW)
#: Идентичность изображаемого мира, когда тест её не назвал.
PEER_WORLD = ('segment-test', 1, 1992, 905)

#: Запросы, отправленные собеседниками (номер → вид, нагрузка): по ним узнаются ответы ядра.
_SENT = {}
#: Запросы ядра, увиденные собеседниками ((вид, токен) → запрос): по ним строятся ответы собеседников.
_SEEN = {}
#: Ядро текущего теста: его идентичность — адрес запросов арбитру и инициатору.
_CURRENT = {'kernel': None}


def register_kernel(kernel):
    """Ядро текущего теста для опоры (адрес запросов арбитру и инициатору), когда ядро собрано не `make_lock_kernel`."""
    _CURRENT['kernel'] = kernel


def _world(payload):
    from kernel.channels.kinds import check_world_identity
    world = payload.get('world')
    return check_world_identity(world, 'мир') if world else PEER_WORLD


class _View:
    """Единица «как волна»: у ответа ядра нет нагрузки — она собирается из ответа и нагрузки запроса."""

    __slots__ = ('kind', 'payload', 'request_id', 'reply')

    def __init__(self, kind, payload, request_id, reply):
        self.kind = kind
        self.payload = payload
        self.request_id = request_id
        self.reply = reply


class _Unit:
    __slots__ = ('kind', 'value')

    def __init__(self, value):
        self.kind = KIND_OBJECT
        self.value = value


def wave(kind, **payload):
    """От собеседника: запрос такта лока (`freeze`/`do`/`thaw` — дереву; `request`/`release`/`withdraw` — корню;
    `expired` — инициатору без ответа) либо ответ («залочился», «сделано», «разлочился», грант) на запрос ядра того
    же такта с тем же токеном, увиденный раньше через `wave_from`."""
    kernel = _CURRENT['kernel']
    if kind in REPLY_OF:
        seen = _SEEN.get((REPLY_OF[kind], payload.get('token')))
        error = payload.get('error')
        result = payload.get('result', True if error is None else None)
        if seen is None:                                     # чужой токен: ответ на неизвестный ядру запрос
            return WorldReply(token_bytes(), kernel.channels.world_identity, _world(payload), 0, None, 'unknown')
        return WorldReply(seen.request_id, seen.initiator, _world(payload), int(payload.get('children', 0)), result,
                          error)
    if kind in TREE_KINDS:
        scope, target, reply = SCOPE_TREE, None, True
    elif kind == KIND_EXPIRED:
        scope, target, reply = SCOPE_WORLD, kernel.channels.world_identity, False
    else:
        scope, target, reply = SCOPE_ROOT, None, True
    request = WorldRequest(token_bytes(), _world(payload), scope, target, kind, dict(payload), 5.0, reply)
    _SENT[request.request_id] = (kind, dict(payload))
    return request


def is_lock_request(unit, kind=None, token=None):
    value = unit.value
    return (unit.kind == KIND_OBJECT and isinstance(value, WorldRequest) and (kind is None or value.kind == kind)
            and (token is None or value.payload.get('token') == token))


def _matches(kind, token):
    if kind in REPLY_OF:
        def predicate(unit):
            value = unit.value
            if unit.kind != KIND_OBJECT or not isinstance(value, WorldReply) or value.request_id not in _SENT:
                return False
            sent_kind, payload = _SENT[value.request_id]
            return sent_kind == REPLY_OF[kind] and (token is None or payload.get('token') == token)
        return predicate
    if kind in TREE_KINDS or kind in (KIND_REQUEST, KIND_RELEASE, KIND_WITHDRAW, KIND_EXPIRED):
        return lambda unit: is_lock_request(unit, kind, token)
    return lambda unit: Peer.is_wave(unit, kind)                 # обычная волна рассылки


def _as_wave(unit, kind):
    if unit is None:
        return None
    value = unit.value
    if isinstance(value, WorldRequest):
        _SEEN[(value.kind, value.payload.get('token'))] = value
        return unit
    if isinstance(value, Wave):
        return unit
    sent_kind, payload = _SENT[value.request_id]
    view = {'token': payload.get('token'), 'world': list(value.world), 'children': value.forwarded}
    if value.error is not None:
        view['error'] = value.error
    else:
        view['result'] = value.result
    return _Unit(_View(kind, view, value.request_id, value))


class _WorldLockMixin:
    def make_lock_kernel(self, uplink=None, **overrides):
        values = dict(LOCK_SETTINGS)
        values.update(overrides)
        kernel, peer = self.make_channels_kernel(uplink=uplink, **values)
        register_kernel(kernel)
        return kernel, peer

    @staticmethod
    def payload_of(unit):
        return unit.value.payload

    def wave_from(self, peer, kind, seconds=DEADLINE, token=None):
        """Следующий запрос ядра такта `kind` (или ответ ядра на запрос собеседника того же такта) с токеном `token`,
        если задан, — синхронное чтение конечной точки — или `None`."""
        return _as_wave(peer.next_unit(_matches(kind, token), seconds), kind)

    async def wave_from_async(self, peer, kind, seconds=DEADLINE, token=None):
        return _as_wave(await peer.next_unit_async(_matches(kind, token), seconds), kind)


class WorldLockContractCase(_WorldLockMixin, ChannelsContractCase):
    pass


class WorldLockAsyncContractCase(_WorldLockMixin, ChannelsAsyncContractCase):
    pass
