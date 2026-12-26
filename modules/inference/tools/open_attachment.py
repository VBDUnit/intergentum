# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Открыть одно вложение или точный путь ленты вызывающего."""
from kernel.entities.chunks import TextChunk
from kernel.modules.model import FUNCTION_ATOMIC
from kernel.multimodal import EffectorRouteError
from kernel.tools import ToolArgument
from modules.inference import state
from modules.inference.conversion import prepare

NAME = 'open_attachment'
TIMEOUT = 3600
TEXT_TYPE = 'text/plain'
FEED_PREFIX = '/mnt/attachments_in_feed_as_files/'

DESCRIPTOR = dict(
    name=NAME,
    description={
        'ru': 'Открыть одно вложение по полной ссылке attach_… или точному пути проекции ленты.',
        'en': 'Open one attachment by its full attach_ reference or by an explicit feed path.',
    },
    arguments=(
        ToolArgument('file_id', 'chunks', {'ru': 'полная ссылка на одно вложение',
                                           'en': 'one full attachment reference'}, optional=True),
        ToolArgument('feed_path', 'text', {'ru': 'абсолютный путь ленты вместо ссылки',
                                           'en': 'absolute feed projection path instead of a reference'}, optional=True),
    ),
    default_timeout=TIMEOUT,
)


async def body(file_id=None, feed_path=None):
    ctx = state.CTX
    if (file_id is None) == (feed_path is None):
        return 'Supply exactly one of file_id and feed_path.'
    if feed_path is not None:
        if not feed_path.replace('\\', '/').startswith(FEED_PREFIX) or not ctx.kernel_module_exists_atomic('files'):
            return 'Expected an accessible feed attachment path.'
        if not any(fn.name == 'feed_attachment' and fn.function_class == FUNCTION_ATOMIC
                   and fn.signature == '(path, caller=None)' for fn in ctx.kernel_get_module_public_functions_atomic('files')):
            return 'The files module cannot open a feed attachment by path.'
        chunk = ctx.kernel_call_module_function_atomic('files', 'feed_attachment', feed_path)
        if chunk is None:
            return 'Attachment not found in the accessible feed.'
    elif len(file_id) == 1:
        chunk = file_id[0]
    else:
        return 'Expected exactly one attachment.'
    if isinstance(chunk, TextChunk):
        return chunk.text
    file_id = chunk.attachment_reference
    content_type = await prepare.content_type_async(ctx, chunk)
    try:
        chain = ctx.kernel_find_route_non_atomic(content_type, TEXT_TYPE)
    except EffectorRouteError:
        chain = None
    if chain is None:
        return f'Attachment {file_id} ({content_type}) cannot be opened for this model.'
    result = await chain.run_async(await prepare.typed_async(ctx, chunk, content_type))
    converted = getattr(result, 'text', None)
    return converted if converted is not None else result


TOOLS = ((DESCRIPTOR, body),)
