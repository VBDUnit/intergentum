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
