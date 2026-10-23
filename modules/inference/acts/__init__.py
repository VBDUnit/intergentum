# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта актов модуля (арх §10; ТЗ 2.2 §2.6): тройка генерации и список моделей — категории `inference`,
`network`, `external`, токен — секретный аргумент. Все асинхронные, голые, публичные. Регистрирует `main.py`.
HTTP-клиент общего назначения — у поставщика `net` (`net.http_client.*`)."""
from kernel.acts import ASYNC, ActArgument
from modules.inference.acts import generation

CATEGORIES = ('inference', 'network', 'external')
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
SYNC_CLASS = ASYNC
