# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта домена HTTP-клиента (`net.http_client.*`)."""
from kernel.acts import ActArgument
from modules.net.acts import owners
from modules.net.acts.client import bodies
from modules.net.acts.passport import act

_REQUEST = (
    ActArgument('method', kind='str'), ActArgument('url', kind='str'), ActArgument('headers', secret=True),
    ActArgument('body'), ActArgument('timeout', kind='float'), ActArgument('connect_timeout', kind='float'),
    ActArgument('proxy', kind='str'), ActArgument('wire', kind='str'))

PASSPORTS = (
    act('net.http_client.request', bodies.request, _REQUEST,
        'HTTP-запрос: метод, адрес, заголовки, тело, сроки, прокси, соединение (stdlib | chrome) → '
        '{status, headers, body} (тело целиком)',
        # Ресурс не переживает вызов — владельца нет.
        wrapper=owners.opening('net.http_client.request', 8, ('client_numbers', 'proxy'), owned=False)),
    act('net.http_client.stream.begin', bodies.stream_begin, _REQUEST + (
        ActArgument('include_heads', kind='bool'), ActArgument('deadline', kind='float'),
        ActArgument('connect_deadline', kind='float')),
        'открыть ответ HTTP для чтения порциями → {talon, status, headers}; для stdlib include_heads добавляет '
        'блоки head_bytes, deadline и connect_deadline — монотонные сроки передачи и подключения',
        wrapper=owners.opening('net.http_client.stream.begin', 11, ('client_numbers', 'proxy'))),
    act('net.http_client.stream.next', bodies.stream_next, (ActArgument('talon', kind='talon'),),
        'следующая порция тела ответа (как пришла, ≤ 64 КБ) → {data, done}'),
    act('net.http_client.stream.finish', bodies.stream_finish, (ActArgument('talon', kind='talon'),),
        'закрыть ответ: дочитан — соединение в пул, иначе закрыть; висящий next просыпается'),
)
