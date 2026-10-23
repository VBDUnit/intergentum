# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела приватных служебных актов диагностики (ТЗ модуля net §6.5 «Служебные приватные»; тулы — §6.6):
`net.status.read` — снимок реестра живых ресурсов; `net.port.check` — свободен ли порт (пробный bind).

Снимок несёт только адреса, порты, владельцев и счётчики: тел, заголовков, адресов запросов с query-строкой в нём не
бывает (арх net §14а, redaction)."""
import time

from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
from modules.net.acts import resources
from modules.net.acts.client.core import Exchange
from modules.net.acts.server.bodies import bind_socket
from modules.net.acts.server.core import Listener
from modules.net.acts.tcp.core import TcpConnection, TcpListener
from modules.net.acts.ws.core import WebSocket
from sync.base import deadline_sanity
from sync.threads import run_blocking

#: Срок пробного bind в пуле: локальная операция ОС — секунды с запасом.
STEP_DEADLINE = 30.0

LISTENERS = (Listener, TcpListener)
PORT_FREE = 'free'
PORT_BUSY = 'busy'
PORT_OURS = 'ours'


def _listener_row(listener):
    return {'domain': listener.kind, 'address': listener.address, 'port': listener.port,
            'owner_module': listener.owner_module, 'owner_activity': listener.owner_activity,
            'connections': listener.connection_count(), 'limit_rejected': listener.limit_total.get(),
            'tls': listener.tls is not None}


async def status_read(*, quarantine):
    """Снимок: слушатели (HTTP и TCP), входящие соединения всего, открытые ответы клиента, исходящие соединения TCP,
    веб-сокеты, соединения в пуле."""
    hub = resources.hub(quarantine)
    listeners = []
    responses = 0
    outgoing_tcp = 0
    websockets = 0
    for _key, resource in hub.resources.snapshot():
        if isinstance(resource, LISTENERS) and not resource.closed:
            listeners.append(_listener_row(resource))
        elif isinstance(resource, Exchange):
            responses += 1
        elif isinstance(resource, TcpConnection) and resource.listener is None:
            outgoing_tcp += 1
        elif isinstance(resource, WebSocket):
            websockets += 1
    listeners.sort(key=lambda row: (row['port'], row['address']))
    return {'listeners': listeners, 'connections': hub.connections.get(), 'client_responses': responses,
            'outgoing_tcp': outgoing_tcp, 'websockets': websockets, 'pool_idle': hub.pool.size()}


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
    for _key, resource in resources.hub(quarantine).resources.snapshot():
        if isinstance(resource, LISTENERS) and not resource.closed and resource.port == port:
            return {'state': PORT_OURS, 'address': bind, 'port': port, 'reason': '',
                    'listener': _listener_row(resource)}
    free, reason = await run_blocking(_probe, bind, port, sanity=deadline_sanity(STEP_DEADLINE, time.monotonic))
    return {'state': PORT_FREE if free else PORT_BUSY, 'address': bind, 'port': port, 'reason': reason,
            'listener': None}
