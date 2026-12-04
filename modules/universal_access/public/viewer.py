# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд просмотрщика сохранённых веб-страниц."""
import asyncio

from kernel.entities.chunks import TextChunk
from modules.universal_access import state
from modules.universal_access.effectors.preview import PREPARE, REFERENCES
from modules.universal_access.lib import web_preview
from modules.universal_access.lib.html_to_md._images import _CONTENT_TYPE_MAP, _sniff_format
from sync.threads import run_blocking

FUNCTION = 'render_html_view'
LIMITS_FUNCTION = 'html_preview_limits'
PARALLEL_READS = 16


def html_preview_limits():
    settings = state.SETTINGS.html_preview
    return settings.auto_bytes, settings.manual_bytes


async def _read_image(read):
    chunk = await read()
    if chunk is None:
        return None
    body = chunk.try_read(0, chunk.size)
    if body is None:
        body = await chunk.read_all_async()
    data = bytes(body)
    hint = chunk.type_hint
    if hint not in web_preview.IMAGE_TYPES:
        extension, unsafe = _sniff_format(data[:32])
        hint = None if unsafe else _CONTENT_TYPE_MAP.get(extension)
    return (hint, data) if hint in web_preview.IMAGE_TYPES else None


async def _read_images(plan):
    found = {}
    names = list(plan)
    for offset in range(0, len(names), PARALLEL_READS):
        batch = names[offset:offset + PARALLEL_READS]
        async with asyncio.TaskGroup() as group:
            reads = {name: group.create_task(_read_image(plan[name][1])) for name in batch}
        found.update((name, read.result()) for name, read in reads.items() if read.result() is not None)
    return found


async def render_html_view(chunk_id, op, args, api):
    """Подготовить статическое представление видимого в окне чанка."""
    if op != 'preview':
        return 'struct', {'error': 'unknown_op'}
    mime = api.type_hint
    archive = mime == web_preview.MHTML or (api.chunk.extension or '').casefold() in web_preview.MHTML_EXTENSIONS
    if not archive and mime not in web_preview.HTML_TYPES:
        return 'struct', {'error': 'unsupported'}
    _, manual_limit = html_preview_limits()
    budget = min(manual_limit, api.preview_limit) if api.preview_limit is not None else manual_limit
    limit_error = 'preview_too_large' if budget < manual_limit else 'too-large'
    charset = api.meta().get('content_type') or ''
    images = {}
    if not archive and api.companion_files is not None:
        refs = await state.CTX.kernel_get_effector_atomic(REFERENCES).invoke_async(
            api.chunk, {'charset': charset, 'limit': budget})
        if refs['error']:
            return 'struct', {'error': limit_error if refs['error'] == 'render-limit' else refs['error']}
        if refs['names']:
            plan = await api.companion_files('_files', refs['names'], web_preview.MAX_PART)
            # Не читаем файлы, когда даже одна копия каждой картинки в base64 исчерпает лимит.
            if sum(4 * ((size + 2) // 3) for size, _read in plan.values()) > budget:
                return 'struct', {'error': limit_error}
            images = await _read_images(plan)
    prepared = await state.CTX.kernel_get_effector_atomic(PREPARE).invoke_async(api.chunk, {
        'archive': archive, 'limit': budget, 'charset': charset, 'names': list(images),
    })
    if isinstance(prepared, TextChunk):
        if prepared.text == 'render-limit':
            return 'struct', {'error': limit_error}
        return 'struct', {'error': prepared.text}
    html = bytes(await prepared.read_all_async())
    if images:
        html = await run_blocking(web_preview.inline_images, html, tuple(images.values()), budget, sanity=state.alive)
        if html is None:
            return 'struct', {'error': limit_error}
    return 'text/html', html
