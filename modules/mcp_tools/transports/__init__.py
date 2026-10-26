# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорты до серверов MCP: база (`base`) и наследники по транспорту модели конфига. Новый транспорт — наследник
и строка в `TRANSPORTS`; менеджер серверов знает только базу."""
from modules.mcp_tools.transports.http import StreamableHttpTransport
from modules.mcp_tools.transports.legacy_sse import LegacySseTransport
from modules.mcp_tools.transports.stdio import StdioTransport

TRANSPORTS = {cls.name: cls for cls in (StdioTransport, StreamableHttpTransport, LegacySseTransport)}
