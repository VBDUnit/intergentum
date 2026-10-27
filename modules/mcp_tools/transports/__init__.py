# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорты до серверов MCP: база (`base`) и наследники по транспорту модели конфига. Новый транспорт — наследник
и строка в `TRANSPORTS`; менеджер серверов знает только базу."""
from modules.mcp_tools.transports.stdio import StdioTransport

TRANSPORTS = {StdioTransport.name: StdioTransport}
