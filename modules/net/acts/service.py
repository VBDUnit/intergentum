# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела приватных служебных актов (ТЗ модуля net §6.5 «Служебные приватные»): `net.resources.release` — закрыть
ресурсы владельца (сторож утечек, выгрузка); `net.status.read` — снимок реестра живых ресурсов; `net.port.check` —
свободен ли порт (пробный bind).

Все три работают через общий интерфейс ресурса (`acts/resource.py`: домен, роль, владелец, `close`, `status_row`) и
не знают классов доменов — новый домен в них ничего не правит. Снимок несёт только адреса, порты, владельцев и счётчики
(арх net §14а, redaction)."""
import time

from kernel.acts import ActArgument
from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
from kernel.acts.model import PRIVATE
from modules.net.acts import resources
from modules.net.acts.passport import LOCAL, act
from modules.net.acts.resource import ROLE_LISTENER
from modules.net.acts.sockets import STEP_DEADLINE, bind_socket
from sync.base import deadline_sanity
from sync.threads import run_blocking

PORT_FREE = 'free'
PORT_BUSY = 'busy'
PORT_OURS = 'ours'


async def release(owner_kind, owner, *, quarantine):
    """Закрыть ресурсы владельца → сколько закрыто. Вежливость не нужна: владелец умер."""
    if owner_kind not in (resources.OWNER_EXECUTION, resources.OWNER_MODULE, resources.OWNER_ALL):
        raise ActRefusedValueError(f'вид владельца — execution / module / all, получено {owner_kind!r}')
    closed = 0
    hub = resources.hub(quarantine)
    # Сначала закрываем источники принятых соединений. Повторный снимок включает детей,
    # принятых во время закрытия; дочерняя регистрация сама проверяет закрытие родителя.
    listeners = [r for r in hub.owned_by(owner_kind, owner) if r.role == ROLE_LISTENER]
    for resource in listeners:
        resource.close()
        resource.force_close()
        hub.remove(resource)
    closed += len(listeners)
    for resource in hub.owned_by(owner_kind, owner):
        resource.close()
        resource.force_close()
        hub.remove(resource)
        closed += 1
    if owner_kind == resources.OWNER_ALL:
        hub.pool.clear()                                 # простаивающие соединения клиента — ничьи, уходят с модулем
    return closed


def _open_listeners(hub):
    for _key, resource in hub.resources.snapshot():
        if resource.role == ROLE_LISTENER and not resource.closed:
            yield resource


async def status_read(*, quarantine):
    """Снимок: `listeners` — строки слушателей всех доменов; `open` — прочие живые ресурсы, счёт по «домен.роль»
    (`http_client.response`, `tcp.outgoing`, `ws.incoming`, …); `connections` — входящих соединений всего; `pool_idle`
    — простаивающих соединений в пуле клиента."""
    hub = resources.hub(quarantine)
    listeners = sorted((resource.status_row() for resource in _open_listeners(hub)),
                       key=lambda row: (row['port'], row['address'], row['domain']))
    counts = {}
    for _key, resource in hub.resources.snapshot():
        if resource.role != ROLE_LISTENER:
            key = f'{resource.domain}.{resource.role}'
            counts[key] = counts.get(key, 0) + 1
    return {'listeners': listeners, 'open': dict(sorted(counts.items())), 'connections': hub.connections.get(),
            'pool_idle': hub.pool.size()}


def _probe(address, port):
    """Пробный bind теми же правилами, что у слушателя: свободен — значит, `listen` поднимется."""
    try:
        sock = bind_socket(address, port)
    except OSError as error:
        return False, f'{type(error).__name__}: {error.strerror or error}'
    sock.close()
    return True, ''


async def port_check(port, bind, *, quarantine):
    """→ `{state: free | busy | ours, address, port, reason, listener}`; наш слушатель — без пробного bind."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ActRefusedValueError(f'порт — целое 1…65535, получено {port!r}')
    if not isinstance(bind, str) or not bind:
        raise ActRefusedTypeError('адрес — непустая строка')
    for listener in _open_listeners(resources.hub(quarantine)):
        if listener.port == port:
            return {'state': PORT_OURS, 'address': bind, 'port': port, 'reason': '',
                    'listener': listener.status_row()}
    free, reason = await run_blocking(_probe, bind, port, sanity=deadline_sanity(STEP_DEADLINE, time.monotonic))
    return {'state': PORT_FREE if free else PORT_BUSY, 'address': bind, 'port': port, 'reason': reason,
            'listener': None}


RELEASE_ACT = 'net.resources.release'
STATUS_ACT = 'net.status.read'
PORT_CHECK_ACT = 'net.port.check'

PASSPORTS = (
    act(RELEASE_ACT, release, (ActArgument('owner_kind', kind='str'), ActArgument('owner', kind='str')),
        'закрыть ресурсы владельца: activity / module / all → сколько закрыто', categories=LOCAL, visibility=PRIVATE),
    act(STATUS_ACT, status_read, (),
        'снимок живых ресурсов: слушатели (домен, адрес, порт, владелец, соединения, отказы потолком), прочие ресурсы '
        'по «домен.роль», входящие соединения, пул', categories=LOCAL, visibility=PRIVATE),
    act(PORT_CHECK_ACT, port_check, (ActArgument('port', kind='int'), ActArgument('bind', kind='str')),
        'порт свободен / занят / занят нашим слушателем (чьим) — пробным bind', categories=LOCAL, visibility=PRIVATE),
)
