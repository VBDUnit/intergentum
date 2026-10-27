# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mcpwire — протокол MCP (Model Context Protocol) без ввода-вывода: на вход байты и словари, на выход сообщения,
события сессии и разобранные структуры.

Процессов, сокетов, потоков, времени и системы либа не знает: транспорт, ожидание ответов и исполнение обработчиков —
у вызывающего. Поэтому одна либа служит клиенту (модуль `mcp_tools`, оригинал здесь) и будущему серверу (`mcp_server`,
копия). Стандарт — спецификация MCP версий 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25 и JSON-RPC 2.0.

Состав по осям (новое — новым наследником, не правкой базы): `jsonrpc` — сообщения и строгий JSON; `framing` —
кадрирование (`LineFramer` stdio, `SseFramer`, `JsonBodyFramer`); `versions` — версии и их признаки; `session` —
учёт запросов, рукопожатие клиента, реестры обработчиков; `content` — блоки содержимого и base64; `tools` — тулы,
ресурсы, промпты, ответы и прогресс; `oauth` — авторизация OAuth 2.1 (метаданные, PKCE, формы); `schema` — подмножество JSON Schema и перевод аргументов; `urls` — адреса HTTP;
`errors` — ошибки и коды.
"""
from . import content, framing, jsonrpc, oauth, schema, session, tools, urls, versions
from .errors import (ArgumentError, FramingError, McpWireError, MessageError, RemoteError, SchemaError, SessionError,
                     VersionError)

__version__ = '0.1.0'

__all__ = ('content', 'framing', 'jsonrpc', 'oauth', 'schema', 'session', 'tools', 'urls', 'versions', 'ArgumentError', 'FramingError',
           'McpWireError', 'MessageError', 'RemoteError', 'SchemaError', 'SessionError', 'VersionError')
