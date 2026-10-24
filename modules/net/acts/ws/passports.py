# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта домена веб-сокетов (`net.ws.*` и вход со стороны сервера — `net.http_server.upgrade_ws`)."""
from kernel.acts import ActArgument
from modules.net.acts import owners
from modules.net.acts.passport import act
from modules.net.acts.ws import bodies

PASSPORTS = (
    act('net.http_server.upgrade_ws', bodies.upgrade_ws,
        (ActArgument('session', kind='talon'), ActArgument('headers', secret=True)),
        'ответить 101 на рукопожатие веб-сокета и забрать соединение сессии → талон веб-сокета',
        # Владелец — у слушателя сессии: обёртка приносит только числа.
        wrapper=owners.opening('net.http_server.upgrade_ws', 2, ('server_numbers',), owned=False)),
    act('net.ws.connect', bodies.connect,
        (ActArgument('url', kind='str'), ActArgument('headers', secret=True), ActArgument('timeout', kind='float'),
         ActArgument('proxy', kind='str')),
        'открыть веб-сокет: адрес ws(s)://, заголовки, срок, прокси → талон веб-сокета',
        wrapper=owners.opening('net.ws.connect', 4, ('client_numbers', 'proxy'))),
    act('net.ws.recv.begin', bodies.recv_begin, (ActArgument('ws', kind='talon'),),
        'итератор приёма сообщений веб-сокета → талон итератора'),
    act('net.ws.recv.next', bodies.recv_next, (ActArgument('iterator', kind='talon'),),
        'следующее сообщение {kind: text | binary, data, done}; конец — {done, code, reason}'),
    act('net.ws.recv.finish', bodies.recv_finish, (ActArgument('iterator', kind='talon'),),
        'закрыть итератор приёма (веб-сокет живёт)'),
    act('net.ws.send', bodies.send,
        (ActArgument('ws', kind='talon'), ActArgument('data'), ActArgument('kind', kind='str'),
         ActArgument('timeout', kind='float')),
        'отправить сообщение: text — строка, binary — байты'),
    act('net.ws.close', bodies.close,
        (ActArgument('ws', kind='talon'), ActArgument('code', kind='int'), ActArgument('reason', kind='str')),
        'закрыть веб-сокет кадром закрытия с кодом и причиной'),
)
