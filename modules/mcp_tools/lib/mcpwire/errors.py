# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки протокола MCP: что не так и каким кодом JSON-RPC об этом сказать собеседнику."""

#: Коды JSON-RPC 2.0 (спецификация JSON-RPC §5.1) и MCP (спека MCP «Error handling»).
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
#: MCP: ресурс не найден (спека MCP, «Resources → Error handling»).
RESOURCE_NOT_FOUND = -32002


class McpWireError(ValueError):
    """База ошибок либы: собеседник прислал то, что протоколом не является, или вызывающий просит невозможного."""


class FramingError(McpWireError):
    """Поток байт не режется на сообщения: строка длиннее потолка, битый UTF-8, кривое событие SSE."""


class MessageError(McpWireError):
    """Сообщение не JSON-RPC 2.0 (или не MCP): `code` — каким кодом ответить, если на него вообще отвечают."""

    def __init__(self, reason, code=INVALID_REQUEST):
        self.code = code
        self.reason = reason
        super().__init__(reason)


class SessionError(McpWireError):
    """Нарушен порядок сессии: запрос до рукопожатия, чужой id ответа, потолок ожидающих запросов."""


class VersionError(McpWireError):
    """Версии протокола не сошлись: сервер ответил версией, которой клиент не знает или не разрешает."""


class RemoteError(Exception):
    """Собеседник ответил ошибкой JSON-RPC на наш запрос: `code`, `message`, `data` — как прислал."""

    def __init__(self, code, message, data=None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f'{code}: {message}')


class SchemaError(McpWireError):
    """Схема JSON Schema сама битая (не значение не подошло, а схема не читается): `path` — где в схеме."""

    def __init__(self, reason, path=''):
        self.path = path
        super().__init__(f'{path or "#"}: {reason}')


class ArgumentError(McpWireError):
    """Текст аргумента не переводится в значение по схеме: `name` — аргумент, `reason` — словами."""

    def __init__(self, name, reason):
        self.name = name
        self.reason = reason
        super().__init__(f'{name}: {reason}')
