# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Открыть содержимое вложения по видимому имени или точному абсолютному адресу в ленте."""
from kernel.entities.predicates import MessagePredicate, SearchOptions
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
        'ru': ('Открыть вложение по видимому имени или полному пути '
               '/mnt/attachments_in_feed_as_files/<id>/report.png. Вернуть содержимое в понятном модели виде.'),
        'en': ('Open an attachment by its displayed name or its full path '
               '/mnt/attachments_in_feed_as_files/<id>/report.png. Return the content in a form the model can read.'),
    },
    arguments=(ToolArgument('file_id', 'text', {'ru': 'видимое имя вложения или полный путь к нему',
                                                'en': 'displayed attachment name or its full path'}),),
    default_timeout=TIMEOUT,
)


def _find(ctx, tool_activity, file_id):
    if file_id.replace('\\', '/').startswith(FEED_PREFIX):
        if ctx.kernel_module_exists_atomic('files'):
            return ctx.kernel_call_module_function_atomic('files', 'feed_attachment', file_id)
        return None
    if not file_id:
        return None
    predicate = MessagePredicate(chunk_name=file_id)
    found = ctx.kernel_find_message_ascending_atomic(tool_activity.emitter_id, predicate, SearchOptions())
    return predicate.matching_chunk(found[1]) if found is not None else None


async def body(file_id):
    ctx = state.CTX
    chunk = _find(ctx, ctx.kernel_get_current_activity_atomic(), file_id)
    if chunk is None:
        return f'Attachment {file_id} not found in this conversation or above it.'
    text = getattr(chunk, 'text', None)
    if text is not None:
        return text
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
