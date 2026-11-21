# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело аватара — одно на все MCP-тулы (арх §7 «Тело аватара»), со схемой, выбранной при создании вызова.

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
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolFailedError
from modules.mcp_tools import state, texts
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.lib.mcpwire import content as wire_content, jsonrpc, schema as wire_schema, tools as wire_tools
from modules.mcp_tools.schema import tool_limits
from modules.mcp_tools.servers.connection import ServerDownError
from modules.mcp_tools.servers.manager import ServerUnavailableError

#: Сколько байт сырого JSON незнакомого блока показать агенту: начала хватает понять, что это; блок целиком бывает
#: мегабайтами.
RAW_EXCERPT = 2000


SERVER_DOWN = 'mcp_tools.server_down'
SERVER_UNAVAILABLE = 'mcp_tools.server_unavailable'
BAD_ANSWER = 'mcp_tools.bad_answer'
#: Мета текстового чанка ссылки на ресурс, который не вытянут (арх §6).
RESOURCE_URI_META = 'mcp.resource_uri'
OUTPUT_ATTACHMENT_META = 'mcp_tools.output_attachment'


def _failed(code, server, tool, text):
    """Отказ вызова по вине сервера: текст — агенту, оповещение — без содержимого вызова (Redaction §14а)."""
    return ToolFailedError(code, text, notice=f'сервер MCP {server!r}, тул {tool!r}: {code}')


async def body(**arguments):
    activity = state.CTX.kernel_get_current_activity_atomic()
    _, binding = state.MANAGER.call_avatars.try_remove(activity.id)
    return await invoke_async(activity.id, activity.tool_name, binding, arguments)


async def invoke_async(activity_id, name, binding, arguments):
    ctx = state.CTX
    manager = state.MANAGER
    avatar, record = binding if binding is not None else (None, None)
    server = avatar.plan.server if avatar is not None else '?'
    if record is None or manager.record(server) is not record or record.config.disabled:
        raise _failed(SERVER_UNAVAILABLE, server, name, texts.text('tool_gone', tool=name, server=server))
    _, output_kib = tool_limits(manager.settings, server, avatar.plan.mcp_name)
    try:
        connection = await manager.ensure_ready_async(record)
    except ServerUnavailableError as error:
        raise _failed(SERVER_UNAVAILABLE, record.config.name, name, str(error)) from None
    params, problem = await _arguments_async(ctx, avatar, arguments)
    if problem is not None:
        return problem
    token = activity_id.value
    connection.progress.set(token, activity_id)       # уведомления прогресса — только по токенам своих вызовов
    try:
        result = await connection.request_async(
            wire_tools.TOOLS_CALL, wire_tools.call_params(avatar.plan.mcp_name, params, progress_token=token))
    except mcpwire.RemoteError as error:
        return _bounded_answer(ctx, [texts.text('remote_error', code=error.code, message=error.message)], output_kib)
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
    mirrored_content = call.structured == {'content': result.get('content', [])}
    await _resolve_links_async(connection, call)
    return _answer(ctx, avatar, record.config.name, call, output_kib, mirrored_content)


async def _chunk_bytes(chunk, limit):
    """Тело чанка-вложения: текстовый — UTF-8, бинарный — чтением тела (не больше `limit` байт)."""
    if hasattr(chunk, 'text'):
        return chunk.text.encode('utf-8')
    if chunk.size > limit:
        return None
    return await chunk.read_all_async(limit=limit)


async def _binary_argument(ctx, avatar, name, spec, chunks):
    """Вложения агента → base64 по схеме свойства (арх §6 «Выход»): один чанк — строка, массив — список; сверх
    `[limits].max_binary_out_bytes` в сумме — отказ до отправки; медиатип схемы не совпал с подсказкой типа чанка —
    WARNING и отправка (решит сервер). → (значение, `None`) или (`None`, причина)."""
    if spec.encoding != 'base64':
        return None, texts.text('encoding_refused', argument=name, encoding=spec.encoding)
    if not spec.multiple and len(chunks) != 1:
        return None, texts.text('one_chunk', argument=name, count=len(chunks))
    limit = state.SETTINGS.limits.max_binary_out_bytes
    encoded, total = [], 0
    for chunk in chunks:
        data = await _chunk_bytes(chunk, max(limit - total, 0))
        if data is None or total + len(data) > limit:
            size = chunk.size if data is None else total + len(data)
            return None, texts.text('binary_out_too_big', argument=name, size=size, limit=limit)
        total += len(data)
        if spec.media_type and not hasattr(chunk, 'text'):
            expected = ctx.kernel_normalize_type_hint_atomic(spec.media_type)
            if chunk.type_hint and expected and chunk.type_hint != expected:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.binary_dropped',
                                         f'аватар {avatar.name!r}, аргумент {name!r}: тип вложения {chunk.type_hint} '
                                         f'не тот, что ждёт схема ({spec.media_type}) — отправлено как есть')
        encoded.append(wire_content.encode_base64(data))
    return (encoded if spec.multiple else encoded[0]), None


async def _arguments_async(ctx, avatar, arguments):
    """Аргументы агента → (объект `arguments` для `tools/call`, `None`) или (`None`, текст отказа агенту)."""
    schema = avatar.plan.descriptor.input_schema
    params = {}
    issues = []
    for name, value in arguments.items():
        prop, spec = avatar.property_of(name), avatar.spec_of(name)
        if prop is None:
            issues.append(f'{name}: неизвестный аргумент')
            continue
        if spec.binary:
            params[prop], problem = await _binary_argument(ctx, avatar, name, spec, tuple(value))
            if problem is not None:
                return None, problem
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
        chunk = TextChunk(texts.text('resource_link', uri=block.uri))
        chunk.meta.set(AREA_SEMILOCAL, RESOURCE_URI_META, block.uri)
        return chunk
    raw = jsonrpc.encode_json(block.raw).decode('utf-8')
    kind = block.raw.get('type') if isinstance(block.raw, dict) else None
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.unknown_content_block',
                             f'сервер MCP {server!r}: блок ответа вида {kind!r} ({block.reason})')
    return texts.text('unknown_block', kind=kind, raw=raw[:RAW_EXCERPT])


def _structured(ctx, avatar, server, call, items, mirrored_content):
    """Структурный ответ (`structuredContent`, Р7): проверка по `outputSchema` тула; несоответствие — WARNING и
    пометка агенту (ответ не теряется); блоков текста нет — структура текстом JSON."""
    schema = avatar.plan.descriptor.output_schema
    if schema is not None:
        try:
            issues = [str(issue) for issue in wire_schema.validate(call.structured, schema).issues]
        except mcpwire.SchemaError as error:
            issues = [f'схема ответа не читается: {error}']
        if issues:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.structured_invalid',
                                     f'сервер MCP {server!r}, тул {avatar.plan.mcp_name!r}: структура ответа не по '
                                     f'outputSchema ({len(issues)} несоответствий)')
            items.append(texts.text('structured_invalid', issues='; '.join(issues[:5])))
    if not mirrored_content and not any(isinstance(item, str) for item in items):
        items.insert(0, jsonrpc.encode_json(call.structured).decode('utf-8'))


async def _resolve_links_async(connection, call):
    """Ссылки на ресурсы (`resource_link`) — сразу телом: `resources/read` у того же сервера, содержимое встаёт на
    место ссылки (текст — текстовым чанком, `blob` — бинарным). Не тянется: сервер не объявил ресурсы, настройка
    `[tools].resolve_resource_links` выключена, объявленный размер больше `[limits].max_binary_in_bytes`, сервер
    отказал или не ответил — остаётся ссылка (текст с метой `mcp.resource_uri`)."""
    settings = state.SETTINGS
    if not settings.tools.resolve_resource_links or not connection.info.supports('resources'):
        return None
    blocks = []
    for block in call.content:
        blocks.extend(await _read_link_async(connection, settings, block)
                      if isinstance(block, wire_content.ResourceLink) else (block,))
    call.content = tuple(blocks)
    return None


async def _read_link_async(connection, settings, link):
    """Ссылка → блоки содержимого ресурса; не тянется — сама ссылка."""
    if isinstance(link.size, int) and link.size > settings.limits.max_binary_in_bytes:
        return (link,)
    try:
        result = await connection.request_async(wire_tools.RESOURCES_READ, {'uri': link.uri},
                                                timeout=settings.protocol.request_timeout_sec)
        return wire_tools.read_contents(result) or (link,)
    except (mcpwire.RemoteError, mcpwire.McpWireError, ServerDownError, OSError):
        return (link,)                  # ссылка остаётся ссылкой: агенту хватит адреса


def _answer(ctx, avatar, server, call, output_kib, mirrored_content):
    items = [_block(ctx, server, block) for block in call.content]
    if call.structured is not None:
        _structured(ctx, avatar, server, call, items, mirrored_content)
    if not items:
        items.append(texts.text('empty_result'))
    if call.is_error:
        items.insert(0, texts.text('tool_error'))
    return _bounded_answer(ctx, items, output_kib)


def _bounded_answer(ctx, items, output_kib):
    """Весь текст сверх порога идёт в одном вложении; исходные бинарные чанки остаются рядом."""
    lines, attachments = [], []
    for item in items:
        if isinstance(item, str):
            lines.append(item)
        elif isinstance(item, TextChunk):
            lines.append(item.text)
        else:
            attachments.append(item)
    text = '\n'.join(lines)
    data = text.encode('utf-8')
    if len(data) <= output_kib * 1024:
        return text if all(isinstance(item, str) for item in items) else tuple(items)
    chunk = ctx.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='text/plain', extension='txt')
    chunk.meta.set(AREA_SEMILOCAL, OUTPUT_ATTACHMENT_META, True)
    return (texts.text('output_attachment', size=len(data), name=chunk.visible_name), chunk, *attachments)
