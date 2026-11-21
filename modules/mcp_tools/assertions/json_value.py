# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверить MCP-аргумент по тому же значению JSON, которое получит аватар."""
from kernel.rules import AssertionParameter, kit
from modules.mcp_tools.lib.mcpwire.errors import MessageError
from modules.mcp_tools.lib.mcpwire.jsonrpc import decode_json

NAME = 'mcp_tools.json_asserts'


def body(argument, inner, ctx):
    if not isinstance(argument, str):
        return kit.fail(ctx, 'ожидался текст аргумента MCP', 'expected the text of an MCP argument')
    try:
        value = decode_json(argument.strip())
    except MessageError:
        return kit.fail(ctx, 'аргумент MCP не разбирается как JSON', 'the MCP argument is not valid JSON')
    return (yield from kit.transform(value, inner, ctx, ('значения JSON', 'the decoded JSON value')))


DESCRIPTOR = dict(
    name=NAME, body=body, schema=(AssertionParameter('inner', 'assertion'),), sync_allowed=True,
    description='Проверить разобранное значение JSON аргумента MCP вложенным утверждением.',
    prose={'ru': lambda p: f'для значения аргумента MCP в JSON верно: {p["inner"]}',
           'en': lambda p: f'for the MCP argument decoded from JSON: {p["inner"]}'},
)
