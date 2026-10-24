# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы диагностики (арх net §7; ТЗ модуля net §6.6): `check_port` и `get_net_status` — опциональные, группа
`diagnostics`, внешнее взаимодействие — да (пробный bind и чтение реестра живых ресурсов идут приватными актами
`net.port.check` / `net.status.read`). Ответ — текстом на языке системы (навык `tools` §9а: тул сам не переводит;
язык — глобальная переменная `kernel_language`, нет языка — английский).

Снапшот-контракт: состояния пер-исполнения нет, восстановление — рестарт (тулы — мгновенные чтения, идемпотентны)."""
from kernel.tools import ToolArgument
from modules.net import state
from modules.net.acts import PORT_CHECK_ACT, STATUS_ACT

GROUP = 'diagnostics'
#: Таймаут жизни тулов, секунды: оба — мгновенные чтения своего реестра и один пробный bind; класс «быстрые локальные»
#: (`APPENDIX_tool_timeouts`: 60; принцип 19.10 — мгновенным 1–5 минут: таймаут ловит зависание, а не подгоняет работу).
DEFAULT_TIMEOUT = 60
LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'bad_port': {'ru': 'порт — целое число от 1 до 65535, получено «{value}»',
                 'en': 'a port is a whole number from 1 to 65535, got «{value}»'},
    'free': {'ru': 'порт {port} на адресе {address} свободен: слушатель на нём поднимется',
             'en': 'port {port} on {address} is free: a listener can be opened on it'},
    'busy': {'ru': 'порт {port} на адресе {address} занят другой программой или службой ({reason})',
             'en': 'port {port} on {address} is taken by another program or service ({reason})'},
    'ours': {'ru': 'порт {port} занят слушателем этой системы: {listener}',
             'en': 'port {port} is taken by a listener of this system: {listener}'},
    'listener': {'ru': '{domain}{tls} {address}:{port} · владелец {owner} · соединений {connections} · '
                       'отказано сверх потолка {rejected}',
                 'en': '{domain}{tls} {address}:{port} · owner {owner} · connections {connections} · '
                       'refused over the cap {rejected}'},
    'owner': {'ru': 'модуль {module}', 'en': 'module {module}'},
    'owner_activity': {'ru': 'модуль {module}, исполнение тула {activity}',
                       'en': 'module {module}, tool run {activity}'},
    'status_header': {'ru': 'слушателей: {count}', 'en': 'listeners: {count}'},
    'status_none': {'ru': 'слушателей нет', 'en': 'no listeners'},
    'status_totals': {'ru': 'входящих соединений всего: {connections} · соединений в пуле клиента: {pool}',
                      'en': 'incoming connections in total: {connections} · client pool connections: {pool}'},
    'status_open': {'ru': '{label}: {count}', 'en': '{label}: {count}'},
}
#: Подписи доменов и строк «домен.роль» снимка; домен без подписи показывается своим именем (новый домен не ломает
#: вывод — подпись ему добавляется сюда, `modules/net/DEVELOPING.md`).
DOMAINS = {'http_server': 'HTTP', 'tcp': 'TCP'}
OPEN_LABELS = {
    'http_client.response': {'ru': 'открытых ответов клиента HTTP', 'en': 'open HTTP client responses'},
    'tcp.outgoing': {'ru': 'исходящих соединений TCP', 'en': 'outgoing TCP connections'},
    'tcp.incoming': {'ru': 'принятых соединений TCP', 'en': 'accepted TCP connections'},
    'ws.outgoing': {'ru': 'веб-сокетов, открытых нами', 'en': 'WebSockets we opened'},
    'ws.incoming': {'ru': 'веб-сокетов, принятых сервером', 'en': 'WebSockets accepted by the server'},
}


def _language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return (entry.get(_language()) or entry[DEFAULT_LANGUAGE]).format(**values)


def _listener_text(row):
    if row['owner_activity']:
        owner = text('owner_activity', module=row['owner_module'], activity=row['owner_activity'])
    else:
        owner = text('owner', module=row['owner_module'])
    return text('listener', domain=DOMAINS.get(row['domain'], row['domain']), tls='S' if row['tls'] else '',
                address=row['address'], port=row['port'], owner=owner, connections=row['connections'],
                rejected=row['limit_rejected'])


def _port(value):
    """Порт из текста агента → целое или `None` (не число / вне диапазона)."""
    raw = str(value).strip()
    if not raw.isdigit():
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


async def check_port(port, context=None):
    number = _port(port)
    if number is None:
        return text('bad_port', value=port)
    found = (await state.CTX.kernel_get_act_atomic(PORT_CHECK_ACT).run_async(
        number, state.SETTINGS.server.default_bind)).value
    if found['state'] == 'ours':
        return text('ours', port=number, listener=_listener_text(found['listener']))
    return text(found['state'], port=number, address=found['address'], reason=found['reason'])


async def get_net_status(context=None):
    found = (await state.CTX.kernel_get_act_atomic(STATUS_ACT).run_async()).value
    listeners = found['listeners']
    lines = [text('status_header', count=len(listeners)) if listeners else text('status_none')]
    lines += [f'- {_listener_text(row)}' for row in listeners]
    language = _language()
    for key, count in found['open'].items():
        label = OPEN_LABELS.get(key, {})
        lines.append(text('status_open', label=label.get(language) or label.get(DEFAULT_LANGUAGE) or key, count=count))
    lines.append(text('status_totals', connections=found['connections'], pool=found['pool_idle']))
    return '\n'.join(lines)


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


CONTEXT = _argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
                    'why — what we want to find out (used to compress large answers)', optional=True)
PORT = _argument('port', 'номер порта, 1–65535', 'port number, 1–65535')


def _descriptor(body, ru, en, arguments):
    return (dict(name=body.__name__, description={'ru': ru, 'en': en}, arguments=arguments, group=GROUP,
                 external=True, required=False, default_timeout=DEFAULT_TIMEOUT), body)


TOOLS = (
    _descriptor(check_port,
                'Проверить порт на этой машине: свободен ли он, занят другой программой или слушателем самой '
                'системы (тогда — чьим).',
                'Check a port on this machine: whether it is free, taken by another program, or by a listener of the '
                'system itself (then — whose).',
                (PORT, CONTEXT)),
    _descriptor(get_net_status,
                'Сетевое хозяйство системы: открытые слушатели (адрес, порт, владелец, число соединений, отказы сверх '
                'потолка), входящие соединения, открытые исходящие ответы и соединения в пуле.',
                'The system\'s network state: open listeners (address, port, owner, connections, refusals over the '
                'cap), incoming connections, open outgoing responses and pooled connections.',
                (CONTEXT,)),
)
