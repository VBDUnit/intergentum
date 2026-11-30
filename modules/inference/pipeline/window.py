# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бюджет генерации для уже собранного запроса с проверкой окна."""
from kernel.entities.chunks import TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk

OVERFLOW = 'context_window'
UNKNOWN_WINDOW = 'context_window_unknown'
UNMEASURABLE_INPUT = 'context_input_unmeasurable'
PROMPT_MARGIN = 512
MESSAGE_MARGIN = 8


def _input_chunks(request):
    yield TextChunk(request.get('system') or '')
    if request.get('tools'):
        yield TextChunk(str(request['tools']))
    for message in request['messages']:
        content = message.get('content') or ''
        if isinstance(content, str):
            yield TextChunk(content)
        else:
            for part in content:
                if part['type'] == 'text':
                    yield TextChunk(part['text'])
                else:
                    yield DetachedBinaryChunk(part['data'], type_hint=part['media_type'])
        structure = {key: value for key, value in message.items() if key not in ('content', 'role')}
        if structure:
            yield TextChunk(str(structure))


def generation_limit(ctx, request, info, requested, protocol_default):
    """Предел ответа, причина отказа и числовая диагностика для фактической модели."""
    count, unknown = ctx.kernel_get_chunks_tokens_non_atomic(_input_chunks(request), upper_bound=True)
    if unknown:
        return None, UNMEASURABLE_INPUT, {'window_tokens': info.context_window}
    count += PROMPT_MARGIN + MESSAGE_MARGIN * len(request['messages'])
    remaining = info.context_window - count
    estimate = {'input_tokens': count, 'window_tokens': info.context_window, 'remaining_tokens': remaining}
    if remaining <= 0:
        return None, OVERFLOW, estimate
    ceiling = info.max_output or (protocol_default if requested is None else None)
    return min(limit for limit in (remaining, ceiling, requested) if limit), None, estimate
