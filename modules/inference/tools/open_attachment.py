# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `open_attachment` (арх §7, §7.4): содержимое вложения по его видимой форме (`010` §6 — «имя файла», каким модель
видит заглушку) в виде, понятном модели агента. Сравнение — строка целиком, побайтно; область — лента агента и его
родословная в комнате, резолв — ближайший (своя лента → эмиттер → выше); префикс лентовой точки `/mnt/feed/` —
лента агента точно, `/mnt/temp/` и `/mnt/results/` — лента самого тула (единое правило с распознавателем, `044`).
Вне области — честная ошибка текстом.

Вид для модели: текстовый чанк — его текст; бинарный — маршрутизатор `043` в `text/plain` от типа по байтам (подсказка
бывает пустой и лживой: вынутый из архива файл приходит «двоичными данными»; ТЗ 2.2г §1 п.9); пути нет — честный ответ,
что вложение этой модели не открыть.

Снапшот-контракт — рестарт (чтение и конвертация идемпотентны); таймаут — 3600 с (`APPENDIX_tool_timeouts`)."""
from kernel.multimodal import EffectorRouteError
from kernel.tools import ToolArgument
from modules.inference import state
from modules.inference.conversion import prepare

NAME = 'open_attachment'
TIMEOUT = 3600
TEXT_TYPE = 'text/plain'
FEED_PREFIX = '/mnt/feed/'
OWN_PREFIXES = ('/mnt/temp/', '/mnt/results/')

DESCRIPTOR = dict(
    name=NAME,
    description={
        'ru': ('Открыть вложение беседы по его имени (вида report.png): получить содержимое в виде, который ты '
               'понимаешь.'),
        'en': 'Open an attachment of the conversation by its name (like report.png): get its content in a form you '
              'understand.',
    },
    arguments=(ToolArgument('file_id', 'text', {'ru': 'имя вложения, как оно видно в беседе',
                                                'en': 'the attachment name as seen in the conversation'}),),
    default_timeout=TIMEOUT,
)


def _feeds(ctx, tool_activity, file_id):
    """`(имя, ленты по порядку поиска)`: префикс задаёт ленту точно, без префикса — родословная агента вверх."""
    if file_id.startswith(FEED_PREFIX):
        return file_id[len(FEED_PREFIX):], (tool_activity.emitter_id,)
    for prefix in OWN_PREFIXES:
        if file_id.startswith(prefix):
            return file_id[len(prefix):], (tool_activity.id,)
    feeds = []
    current = ctx.kernel_find_activity_atomic(tool_activity.emitter_id)
    while current is not None:
        feeds.append(current.id)
        if current.is_root or current.emitter_id is None:
            break
        current = ctx.kernel_find_activity_atomic(current.emitter_id)
    return file_id, tuple(feeds)


def _find(ctx, feeds, name):
    for feed in feeds:
        for message in ctx.kernel_get_feed_snapshot_non_atomic(feed).messages:
            for chunk in message.chunks:
                if chunk.visible_name == name:
                    return chunk
    return None


async def body(file_id):
    ctx = state.CTX
    name, feeds = _feeds(ctx, ctx.kernel_get_current_activity_atomic(), file_id)
    chunk = _find(ctx, feeds, name)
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
