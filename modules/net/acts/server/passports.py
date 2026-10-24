# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта домена HTTP-сервера (`net.http_server.*`, кроме `upgrade_ws` — он у домена веб-сокетов)."""
from kernel.acts import ActArgument
from modules.net.acts import owners
from modules.net.acts.passport import act
from modules.net.acts.server import bodies

PASSPORTS = (
    act('net.http_server.listen', bodies.listen,
        (ActArgument('port', kind='int'), ActArgument('bind', kind='str'), ActArgument('tls_cert', kind='str'),
         ActArgument('tls_key', kind='str'), ActArgument('max_connections', kind='int'),
         ActArgument('idle_timeout', kind='float'), ActArgument('inbound_idle_timeout', kind='float'),
         ActArgument('outbound_idle_timeout', kind='float')),
        'поднять HTTP-слушатель: порт, адрес, пара TLS, потолок соединений, сроки простоя → талон слушателя',
        wrapper=owners.opening('net.http_server.listen', 8, ('server_numbers', 'default_bind'), bind_notice=True)),
    act('net.http_server.accept.begin', bodies.accept_begin, (ActArgument('listener', kind='talon'),),
        'итератор входящих запросов слушателя → талон итератора'),
    act('net.http_server.accept.next', bodies.accept_next, (ActArgument('iterator', kind='talon'),),
        'следующий элемент: запрос (сессия, метод, путь, заголовки, порция тела, адрес клиента), порция тела '
        'или {done}', wrapper=owners.accept_next_wrapper),
    act('net.http_server.accept.finish', bodies.accept_finish, (ActArgument('iterator', kind='talon'),),
        'закрыть итератор входящих'),
    act('net.http_server.send', bodies.send,
        (ActArgument('session', kind='talon'), ActArgument('status', kind='int'), ActArgument('headers', secret=True),
         ActArgument('body', kind='bytes'), ActArgument('more', kind='bool'), ActArgument('timeout', kind='float')),
        'ответ в сессию порцией: статус и заголовки — в первой; more — будут ещё → байт в очереди сессии'),
    act('net.http_server.close', bodies.close, (ActArgument('talon', kind='talon'),),
        'закрыть сессию или слушатель (живым сессиям — дописать текущий ответ)'),
)
