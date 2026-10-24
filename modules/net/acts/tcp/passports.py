# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта домена TCP (`net.tcp.*`)."""
from kernel.acts import ActArgument
from modules.net.acts import owners
from modules.net.acts.passport import act
from modules.net.acts.tcp import bodies

PASSPORTS = (
    act('net.tcp.connect', bodies.connect,
        (ActArgument('host', kind='str'), ActArgument('port', kind='int'), ActArgument('timeout', kind='float'),
         ActArgument('tls', kind='bool')),
        'подключиться по TCP (TLS — по желанию): хост, порт, срок → талон соединения',
        wrapper=owners.opening('net.tcp.connect', 4, ('client_numbers',))),
    act('net.tcp.listen', bodies.listen,
        (ActArgument('port', kind='int'), ActArgument('bind', kind='str'), ActArgument('max_connections', kind='int'),
         ActArgument('idle_timeout', kind='float')),
        'поднять TCP-слушатель: порт, адрес, потолок соединений, срок молчания принятых → талон слушателя',
        wrapper=owners.opening('net.tcp.listen', 4, ('server_numbers', 'default_bind'), bind_notice=True)),
    act('net.tcp.accept.begin', bodies.accept_begin, (ActArgument('listener', kind='talon'),),
        'итератор входящих соединений TCP-слушателя → талон итератора'),
    act('net.tcp.accept.next', bodies.accept_next, (ActArgument('iterator', kind='talon'),),
        'следующее входящее соединение: {connection, peer: {address, port}} или {done}'),
    act('net.tcp.accept.finish', bodies.accept_finish, (ActArgument('iterator', kind='talon'),),
        'закрыть итератор входящих TCP'),
    act('net.tcp.read.begin', bodies.read_begin, (ActArgument('connection', kind='talon'),),
        'итератор чтения соединения TCP → талон итератора'),
    act('net.tcp.read.next', bodies.read_next, (ActArgument('iterator', kind='talon'),),
        'следующая порция байт как пришла (≤ 64 КБ) → {data, done}; done — собеседник закрыл передачу'),
    act('net.tcp.read.finish', bodies.read_finish, (ActArgument('iterator', kind='talon'),),
        'закрыть итератор чтения TCP (соединение живёт)'),
    act('net.tcp.write', bodies.write,
        (ActArgument('connection', kind='talon'), ActArgument('data', kind='bytes'),
         ActArgument('timeout', kind='float')),
        'записать байты в соединение TCP целиком'),
    act('net.tcp.close', bodies.close, (ActArgument('talon', kind='talon'),),
        'закрыть соединение, слушатель или итератор TCP'),
)
