# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов модуля `net` (арх net §10; ТЗ модуля net §6.5). Регистрирует `main.py`.

Все акты асинхронные: сеть и диск — ввод-вывод. Категории — (`network`, `external`); служебные — (`network`, `local`).
Заголовки — секретный аргумент (могут нести токены). Открывающие ресурс акты — обёрнутые: обёртка пишет владельца."""
from kernel.acts import ASYNC, ActArgument
from kernel.acts.model import KIND_BARE, KIND_WRAPPED, PRIVATE, PUBLIC
from modules.net.acts import local, owners, status
from modules.net.acts.client import bodies as client
from modules.net.acts.server import bodies as server
from modules.net.acts.tcp import bodies as tcp
from modules.net.acts.ws import bodies as ws

EXTERNAL = ('network', 'external')
LOCAL = ('network', 'local')
RELEASE_ACT = 'net.resources.release'
STATUS_ACT = 'net.status.read'
PORT_CHECK_ACT = 'net.port.check'


def _act(name, body, arguments, description, *, categories=EXTERNAL, wrapper=None, visibility=PUBLIC):
    return {'name': name, 'body': body, 'arguments': arguments, 'description': description, 'categories': categories,
            'kind': KIND_WRAPPED if wrapper is not None else KIND_BARE, 'wrapper': wrapper, 'visibility': visibility}


_REQUEST_ARGUMENTS = (
    ActArgument('method', kind='str'), ActArgument('url', kind='str'), ActArgument('headers', secret=True),
    ActArgument('body'), ActArgument('timeout', kind='float'), ActArgument('connect_timeout', kind='float'),
    ActArgument('proxy', kind='str'))

ACTS = (
    _act('net.http_server.listen', server.listen,
         (ActArgument('port', kind='int'), ActArgument('bind', kind='str'), ActArgument('tls_cert', kind='str'),
          ActArgument('tls_key', kind='str'), ActArgument('max_connections', kind='int'),
          ActArgument('idle_timeout', kind='float'), ActArgument('inbound_idle_timeout', kind='float'),
          ActArgument('outbound_idle_timeout', kind='float')),
         'поднять HTTP-слушатель: порт, адрес, пара TLS, потолок соединений, сроки простоя → талон слушателя',
         wrapper=owners.listen_wrapper),
    _act('net.http_server.accept.begin', server.accept_begin, (ActArgument('listener', kind='talon'),),
         'итератор входящих запросов слушателя → талон итератора'),
    _act('net.http_server.accept.next', server.accept_next, (ActArgument('iterator', kind='talon'),),
         'следующий элемент: запрос (сессия, метод, путь, заголовки, порция тела, адрес клиента), порция тела '
         'или {done}', wrapper=owners.accept_next_wrapper),
    _act('net.http_server.accept.finish', server.accept_finish, (ActArgument('iterator', kind='talon'),),
         'закрыть итератор входящих'),
    _act('net.http_server.send', server.send,
         (ActArgument('session', kind='talon'), ActArgument('status', kind='int'), ActArgument('headers', secret=True),
          ActArgument('body', kind='bytes'), ActArgument('more', kind='bool'), ActArgument('timeout', kind='float')),
         'ответ в сессию порцией: статус и заголовки — в первой; more — будут ещё → байт в очереди сессии'),
    _act('net.http_server.close', server.close, (ActArgument('talon', kind='talon'),),
         'закрыть сессию или слушатель (живым сессиям — дописать текущий ответ)'),
    _act('net.http_client.request', client.request, _REQUEST_ARGUMENTS,
         'HTTP-запрос: метод, адрес, заголовки, тело, сроки, прокси → {status, headers, body} (тело целиком)',
         wrapper=owners.request_wrapper),
    _act('net.http_client.stream.begin', client.stream_begin, _REQUEST_ARGUMENTS,
         'открыть ответ HTTP для чтения порциями → {talon, status, headers}', wrapper=owners.stream_begin_wrapper),
    _act('net.http_client.stream.next', client.stream_next, (ActArgument('talon', kind='talon'),),
         'следующая порция тела ответа (как пришла, ≤ 64 КБ) → {data, done}'),
    _act('net.http_client.stream.finish', client.stream_finish, (ActArgument('talon', kind='talon'),),
         'закрыть ответ: дочитан — соединение в пул, иначе закрыть; висящий next просыпается'),
    _act('net.tcp.connect', tcp.connect,
         (ActArgument('host', kind='str'), ActArgument('port', kind='int'), ActArgument('timeout', kind='float'),
          ActArgument('tls', kind='bool')),
         'подключиться по TCP (TLS — по желанию): хост, порт, срок → талон соединения',
         wrapper=owners.tcp_connect_wrapper),
    _act('net.tcp.listen', tcp.listen,
         (ActArgument('port', kind='int'), ActArgument('bind', kind='str'), ActArgument('max_connections', kind='int'),
          ActArgument('idle_timeout', kind='float')),
         'поднять TCP-слушатель: порт, адрес, потолок соединений, срок молчания принятых → талон слушателя',
         wrapper=owners.tcp_listen_wrapper),
    _act('net.tcp.accept.begin', tcp.accept_begin, (ActArgument('listener', kind='talon'),),
         'итератор входящих соединений TCP-слушателя → талон итератора'),
    _act('net.tcp.accept.next', tcp.accept_next, (ActArgument('iterator', kind='talon'),),
         'следующее входящее соединение: {connection, peer: {address, port}} или {done}'),
    _act('net.tcp.accept.finish', tcp.accept_finish, (ActArgument('iterator', kind='talon'),),
         'закрыть итератор входящих TCP'),
    _act('net.tcp.read.begin', tcp.read_begin, (ActArgument('connection', kind='talon'),),
         'итератор чтения соединения TCP → талон итератора'),
    _act('net.tcp.read.next', tcp.read_next, (ActArgument('iterator', kind='talon'),),
         'следующая порция байт как пришла (≤ 64 КБ) → {data, done}; done — собеседник закрыл передачу'),
    _act('net.tcp.read.finish', tcp.read_finish, (ActArgument('iterator', kind='talon'),),
         'закрыть итератор чтения TCP (соединение живёт)'),
    _act('net.tcp.write', tcp.write,
         (ActArgument('connection', kind='talon'), ActArgument('data', kind='bytes'),
          ActArgument('timeout', kind='float')),
         'записать байты в соединение TCP целиком'),
    _act('net.tcp.close', tcp.close, (ActArgument('talon', kind='talon'),),
         'закрыть соединение, слушатель или итератор TCP'),
    _act('net.http_server.upgrade_ws', ws.upgrade_ws,
         (ActArgument('session', kind='talon'), ActArgument('headers', secret=True)),
         'ответить 101 на рукопожатие веб-сокета и забрать соединение сессии → талон веб-сокета',
         wrapper=owners.upgrade_ws_wrapper),
    _act('net.ws.connect', ws.connect,
         (ActArgument('url', kind='str'), ActArgument('headers', secret=True), ActArgument('timeout', kind='float'),
          ActArgument('proxy', kind='str')),
         'открыть веб-сокет: адрес ws(s)://, заголовки, срок, прокси → талон веб-сокета',
         wrapper=owners.ws_connect_wrapper),
    _act('net.ws.recv.begin', ws.recv_begin, (ActArgument('ws', kind='talon'),),
         'итератор приёма сообщений веб-сокета → талон итератора'),
    _act('net.ws.recv.next', ws.recv_next, (ActArgument('iterator', kind='talon'),),
         'следующее сообщение {kind: text | binary, data, done}; конец — {done, code, reason}'),
    _act('net.ws.recv.finish', ws.recv_finish, (ActArgument('iterator', kind='talon'),),
         'закрыть итератор приёма (веб-сокет живёт)'),
    _act('net.ws.send', ws.send,
         (ActArgument('ws', kind='talon'), ActArgument('data'), ActArgument('kind', kind='str'),
          ActArgument('timeout', kind='float')),
         'отправить сообщение: text — строка, binary — байты'),
    _act('net.ws.close', ws.close,
         (ActArgument('ws', kind='talon'), ActArgument('code', kind='int'), ActArgument('reason', kind='str')),
         'закрыть веб-сокет кадром закрытия с кодом и причиной'),
    _act('net.local.addresses', local.addresses, (),
         'сетевые адреса этой машины → [{address, family, loopback, private, interface}]; основной исходящий — '
         'первым', categories=LOCAL),
    _act(RELEASE_ACT, server.release, (ActArgument('owner_kind', kind='str'), ActArgument('owner', kind='str')),
         'закрыть ресурсы владельца: activity / module / all → сколько закрыто', categories=LOCAL,
         visibility=PRIVATE),
    _act(STATUS_ACT, status.status_read, (),
         'снимок живых ресурсов: слушатели (домен, адрес, порт, владелец, соединения, отказы потолком), входящие '
         'соединения, открытые ответы клиента, соединения в пуле', categories=LOCAL, visibility=PRIVATE),
    _act(PORT_CHECK_ACT, status.port_check, (ActArgument('port', kind='int'), ActArgument('bind', kind='str')),
         'порт свободен / занят / занят нашим слушателем (чьим) — пробным bind', categories=LOCAL,
         visibility=PRIVATE),
)
SYNC_CLASS = ASYNC
