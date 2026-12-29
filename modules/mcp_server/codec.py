# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граница MCP: JSON Schema, нативные чанки и блоки протокола."""

from kernel.entities.chunks import TextChunk

from modules.mcp_server import state
from modules.mcp_server.lib.mcpwire import content, schema


def input_schema(tool, descriptions):
    properties = {}
    required = []
    for arg in tool.arguments:
        if arg.name not in descriptions:
            continue
        value = {'type': 'string', 'description': descriptions[arg.name]}
        if arg.kind == 'chunks':
            binary = {'type': 'string', 'contentEncoding': 'base64'}
            value.pop('type')
            value['anyOf'] = [binary, {'type': 'array', 'minItems': 1, 'items': binary}]
        properties[arg.name] = value
        if not arg.optional:
            required.append(arg.name)
    return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}


def _attachments(value, limit):
    encoded = [value] if isinstance(value, str) else value
    size = sum(content.decoded_size(item) for item in encoded)
    if size > limit:
        raise ValueError('Attachment exceeds the configured limit')
    data = [content.decode_base64(item) for item in encoded]
    return [state.CTX.kernel_create_binary_chunk_from_bytes_atomic(item) for item in data], size


def native_arguments(tool, supplied, descriptions):
    issues = schema.validate(supplied, input_schema(tool, descriptions)).issues
    if issues:
        raise ValueError(str(issues[0]))
    args, chunks = [], []
    remaining = state.SETTINGS.limits.max_request_bytes
    for arg in tool.arguments:
        if arg.name not in supplied:
            continue
        value = supplied[arg.name]
        if arg.kind == 'chunks':
            attachments, size = _attachments(value, remaining)
            remaining -= size
            chunks.extend(attachments)
            value = tuple(attachments)
        args.append((arg.name, value))
    return tuple(args), tuple(chunks)


async def blocks(chunks, version):
    ctx = state.CTX
    remaining = state.SETTINGS.limits.max_response_bytes
    result = []
    for chunk in chunks:
        if isinstance(chunk, TextChunk):
            remaining -= len(chunk.text.encode('utf-8'))
            result.append({'type': 'text', 'text': chunk.text})
        else:
            remaining -= ((chunk.size + 2) // 3) * 4
            if remaining < 0:
                raise ValueError('Tool result exceeds the configured limit')
            detection = await ctx.kernel_detect_content_type_or_ambiguity_async(chunk)
            mime = detection.content_type or chunk.type_hint or 'application/octet-stream'
            encoded = content.encode_base64(await chunk.read_all_async(limit=chunk.size))
            if mime.startswith('image/'):
                result.append({'type': 'image', 'data': encoded, 'mimeType': mime})
            elif version.audio and mime.startswith('audio/'):
                result.append({'type': 'audio', 'data': encoded, 'mimeType': mime})
            else:
                result.append({'type': 'resource', 'resource': {
                    'uri': f'intergentum://attachment/{chunk.id.value}', 'mimeType': mime, 'blob': encoded}})
        if remaining < 0:
            raise ValueError('Tool result exceeds the configured limit')
    return result
