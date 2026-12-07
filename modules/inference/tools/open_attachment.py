# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Открыть содержимое вложения по ID, видимому имени или точному абсолютному адресу в ленте."""
from kernel.entities.chunks import TextChunk, binary_attachment_reference_value
from kernel.entities.predicates import ID_STARTS_WITH, MessagePredicate, SearchOptions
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
        'ru': ('Открыть вложение по полному ID, видимому имени или полному пути '
               '/mnt/attachments_in_feed_as_files/<id>/report.png. Вернуть содержимое в понятном модели виде.'),
        'en': ('Open an attachment by its full ID, displayed name or its full path '
               '/mnt/attachments_in_feed_as_files/<id>/report.png. Return the content in a form the model can read.'),
    },
    arguments=(ToolArgument('file_id', 'text', {'ru': 'полный ID вложения, видимое имя или путь в ленте',
                                                'en': 'full attachment ID, displayed name or feed path'}),),
    default_timeout=TIMEOUT,
)


class AmbiguousAttachment(ValueError):
    """Several visible binary objects have the same case-insensitive ID."""


def _find(ctx, tool_activity, file_id):
    if not file_id:
        return None
    if file_id.replace('\\', '/').startswith(FEED_PREFIX):
        if ctx.kernel_module_exists_atomic('files'):
            return ctx.kernel_call_module_function_atomic('files', 'feed_attachment', file_id)
        return None
    caller = tool_activity.emitter_id or tool_activity.id
    reference = binary_attachment_reference_value(file_id)
    if reference is not None:
        result = ctx.kernel_resolve_binary_chunk_atomic(caller, reference)
        if result.ambiguous:
            raise AmbiguousAttachment(reference)
        if result.chunk is not None or file_id != reference:
            return result.chunk
    # Старые безымянные TextChunk показаны в истории как ID с расширением.
    identifier = reference.partition('.')[0] if reference is not None else None
    predicate = MessagePredicate(chunk_name=file_id, chunk_id_condition=ID_STARTS_WITH, chunk_id_value=identifier)
    found = ctx.kernel_find_message_ascending_atomic(caller, predicate, SearchOptions())
    chunk = predicate.matching_chunk(found[1]) if found is not None else None
    if reference is None or isinstance(chunk, TextChunk) and chunk.id.value == identifier:
        return chunk
    return None


async def body(file_id):
    ctx = state.CTX
    try:
        chunk = _find(ctx, ctx.kernel_get_current_activity_atomic(), file_id)
    except AmbiguousAttachment as error:
        return f'Attachment ID {error} matches multiple attachments in this conversation or above it.'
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
