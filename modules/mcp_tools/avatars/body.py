# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело аватара — одно на все MCP-тулы (арх §7 «Тело аватара»): какой тул вызван, тело узнаёт у ядра
(`kernel_find_current_tool_atomic`), какой MCP-тул какого сервера за ним — у менеджера серверов.

Ход вызова: сервер жив? → нет и поднимаемый — подъём и синхронизация аватаров (общая задача для одновременных
вызовов) → аргументы из текста агента по схеме свойств → проверка по `inputSchema` → `tools/call` с токеном прогресса
→ ответ: блоки содержимого в текст и чанки.

Что агенту — текстом ответа, а что — ошибкой активности: сервер упал, не поднялся или недоступен — штатный отказ тела
со своим кодом (`ToolFailedError` ядра: исход «ошибка», в ленту — честное «сервер MCP упал», оператору — оповещение
`mcp_tools.server_down` / `server_unavailable` / `bad_answer` уровня WARNING, не доклад о поломке модуля; агент
видит систематичность);
отказ по вине вызова — ответ сервера ошибкой JSON-RPC, `isError: true` тула, аргументы не по схеме — текст ответа
(это результат вызова, а не поломка). Отмена активности (таймаут, удаление) отменяет ожидание, и серверу уходит
`notifications/cancelled`.

Проверка `pattern` схем — у сервера: регулярные выражения от чужой стороны системе исполнять можно только своим
движком регулярок, а сервер свою схему проверит сам; локально проверяются типы, перечни, диапазоны, длины.
"""
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolFailedError
from modules.mcp_tools import state, texts
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.lib.mcpwire import content as wire_content, jsonrpc, schema as wire_schema, tools as wire_tools
from modules.mcp_tools.servers.connection import ServerDownError
from modules.mcp_tools.servers.manager import ServerUnavailableError

#: Сколько байт сырого JSON незнакомого блока показать агенту: начала хватает понять, что это; блок целиком бывает
#: мегабайтами.
RAW_EXCERPT = 2000


SERVER_DOWN = 'mcp_tools.server_down'
SERVER_UNAVAILABLE = 'mcp_tools.server_unavailable'
BAD_ANSWER = 'mcp_tools.bad_answer'


def _failed(code, server, tool, text):
    """Отказ вызова по вине сервера: текст — агенту, оповещение — без содержимого вызова (Redaction §14а)."""
    return ToolFailedError(code, text, notice=f'сервер MCP {server!r}, тул {tool!r}: {code}')


async def body(**arguments):
    ctx = state.CTX
    manager = state.MANAGER
    name = ctx.kernel_find_current_tool_atomic()
    avatar = manager.avatar(name)
    record = manager.record(avatar.plan.server) if avatar is not None else None
    if record is None:
        server = avatar.plan.server if avatar is not None else '?'
        raise _failed(SERVER_UNAVAILABLE, server, name, texts.text('tool_gone', tool=name, server=server))
    try:
        connection = await manager.ensure_ready_async(record)
    except ServerUnavailableError as error:
        raise _failed(SERVER_UNAVAILABLE, record.config.name, name, str(error)) from None
    params, problem = _arguments(avatar, arguments)
    if problem is not None:
        return problem
    activity_id = ctx.kernel_get_current_activity_atomic().id
    token = activity_id.value
    connection.progress.set(token, activity_id)       # уведомления прогресса — только по токенам своих вызовов
    try:
        result = await connection.request_async(
            wire_tools.TOOLS_CALL, wire_tools.call_params(avatar.plan.mcp_name, params, progress_token=token))
    except mcpwire.RemoteError as error:
        return texts.text('remote_error', code=error.code, message=error.message)
    except (ServerDownError, OSError) as error:
        details = connection.details
        reason = str(error) + ('\n' + texts.text('stderr', tail=details) if details else '')
        raise _failed(SERVER_DOWN, record.config.name, name,
                      texts.text('server_down', server=record.config.name, reason=reason)) from None
    finally:
        connection.progress.try_remove(token)
    try:
        call = wire_tools.CallResult.from_obj(result)
    except mcpwire.McpWireError as error:
        raise _failed(BAD_ANSWER, record.config.name, name, texts.text(
            'server_down', server=record.config.name, reason=f'ответ tools/call не по протоколу: {error}')) from None
    return _answer(ctx, record.config.name, call)


def _arguments(avatar, arguments):
    """Текст аргументов агента → (объект `arguments` для `tools/call`, `None`) или (`None`, текст отказа агенту)."""
    schema = avatar.plan.descriptor.input_schema
    params = {}
    issues = []
    for name, value in arguments.items():
        prop, spec = avatar.property_of(name), avatar.spec_of(name)
        if prop is None:
            issues.append(f'{name}: неизвестный аргумент')
            continue
        if spec.binary:
            issues.append(texts.text('chunks_later', argument=name))
            continue
        try:
            params[prop] = wire_schema.coerce(prop, value, spec.schema, root=schema)
        except mcpwire.ArgumentError as error:
            issues.append(str(error))
    if not issues:
        try:
            issues = [str(issue) for issue in wire_schema.validate(params, schema).issues]
        except mcpwire.SchemaError:
            issues = []         # схема битая глубже верхних свойств — судить её серверу, своей проверки нет
    if issues:
        return None, texts.text('bad_arguments', issues='; '.join(issues))
    return params, None


def _binary(ctx, server, block, data_text, mime_type):
    limit = state.SETTINGS.limits.max_binary_in_bytes
    size = wire_content.decoded_size(data_text)
    if size > limit:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.binary_dropped',
                                 f'сервер MCP {server!r}: бинарный блок {block.TYPE} {size} байт сверх {limit}')
        return texts.text('binary_dropped', size=size, limit=limit)
    data = wire_content.decode_base64(data_text)
    hint = ctx.kernel_normalize_type_hint_atomic(mime_type) if mime_type else None
    return ctx.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)


def _block(ctx, server, block):
    if isinstance(block, wire_content.Text):
        return block.text
    if isinstance(block, wire_content.Image):        # и Audio — наследник
        return _binary(ctx, server, block, block.data, block.mime_type)
    if isinstance(block, wire_content.EmbeddedResource):
        if block.text is not None:
            return block.text
        return _binary(ctx, server, block, block.blob, block.mime_type)
    if isinstance(block, wire_content.ResourceLink):
        return texts.text('resource_link', uri=block.uri)
    raw = jsonrpc.encode_json(block.raw).decode('utf-8')
    kind = block.raw.get('type') if isinstance(block.raw, dict) else None
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.unknown_content_block',
                             f'сервер MCP {server!r}: блок ответа вида {kind!r} ({block.reason})')
    return texts.text('unknown_block', kind=kind, raw=raw[:RAW_EXCERPT])


def _answer(ctx, server, call):
    items = [_block(ctx, server, block) for block in call.content]
    if not items and call.structured is not None:
        items.append(jsonrpc.encode_json(call.structured).decode('utf-8'))
    if not items:
        items.append(texts.text('empty_result'))
    if call.is_error:
        items.insert(0, texts.text('tool_error'))
    if all(isinstance(item, str) for item in items):
        return '\n'.join(items)
    return tuple(items)
