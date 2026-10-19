# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов модуля (арх §10; ТЗ 2.2 §2.6): тройка генерации и список моделей — категории `inference`,
`network`, `external`, токен — секретный аргумент; временные акты HTTP-клиента поставщика `net` (арх net §10) —
категории `network`, `external`, заголовки — секретный аргумент. Все асинхронные, голые, публичные. Регистрирует
`main.py`."""
from kernel.acts import ASYNC, ActArgument
from modules.inference.acts import generation, net_http

CATEGORIES = ('inference', 'network', 'external')
#: Временные акты поставщика `net` (арх net §10): категории его домена — без `inference`.
NET_CATEGORIES = ('network', 'external')
ACTS = (
    ('inference.generation.begin', generation.begin,
     (ActArgument('family'), ActArgument('dialect'), ActArgument('base_url'), ActArgument('model'),
      ActArgument('request'), ActArgument('options'), ActArgument('token', secret=True)),
     'открыть поток генерации у провайдера: семейство, диалект, адрес, модель, запрос, опции, токен → талон'),
    ('inference.generation.next', generation.next_portion, (ActArgument('talon'),),
     'следующая порция событий потока: {events, done}'),
    ('inference.generation.finish', generation.finish, (ActArgument('talon'), ActArgument('mode')),
     'закрыть поток: completed — дочитан, abort — «достаточно» провайдеру'),
    ('inference.models.list', generation.models_list,
     (ActArgument('family'), ActArgument('dialect'), ActArgument('base_url'), ActArgument('options'),
      ActArgument('token', secret=True)),
     'список моделей провайдера: семейство, диалект, адрес, опции, токен → имена'),
)
NET_ACTS = (
    ('net.http_client.request', net_http.request,
     (ActArgument('method'), ActArgument('url'), ActArgument('headers', secret=True), ActArgument('body'),
      ActArgument('timeout')),
     'HTTP-запрос: метод, адрес, заголовки (секретные), тело, срок → статус, заголовки, тело'),
    ('net.http_client.stream.begin', net_http.stream_begin,
     (ActArgument('method'), ActArgument('url'), ActArgument('headers', secret=True), ActArgument('body'),
      ActArgument('timeout')),
     'открыть ответ HTTP для чтения кусками → талон, статус, заголовки'),
    ('net.http_client.stream.next', net_http.stream_next, (ActArgument('talon'),),
     'следующий кусок тела ответа: {data, done}'),
    ('net.http_client.stream.finish', net_http.stream_finish, (ActArgument('talon'),),
     'закрыть ответ HTTP и погасить талон'),
)
SYNC_CLASS = ASYNC
