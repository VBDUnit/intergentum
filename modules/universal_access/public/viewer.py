# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд просмотрщика сохранённых веб-страниц."""
from kernel.entities.chunks import TextChunk
from modules.universal_access import state
from modules.universal_access.effectors.preview import PREPARE
from modules.universal_access.lib.web_preview import HTML_TYPES, MAX_SOURCE, MHTML, MHTML_EXTENSIONS

FUNCTION = 'render_html_view'


async def render_html_view(chunk_id, op, args, api):
    """Подготовить статическое представление видимого в окне чанка."""
    if op != 'preview':
        return 'struct', {'error': 'unknown_op'}
    mime = api.type_hint
    archive = mime == MHTML or (api.chunk.extension or '').casefold() in MHTML_EXTENSIONS
    if not archive and mime not in HTML_TYPES:
        return 'struct', {'error': 'unsupported'}
    budget = min(MAX_SOURCE, api.preview_limit) if api.preview_limit is not None else MAX_SOURCE
    prepared = await state.CTX.kernel_get_effector_atomic(PREPARE).invoke_async(api.chunk, {
        'archive': archive, 'limit': budget, 'charset': api.meta().get('content_type') or '',
    })
    if isinstance(prepared, TextChunk):
        return 'struct', {'error': prepared.text}
    return 'text/html', bytes(await prepared.read_all_async())
