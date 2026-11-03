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
from kernel.entities.predicates import MessagePredicate, SearchOptions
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


def _find(ctx, tool_activity, file_id):
    """Чанк вложения восходящим поиском ядра (`kernel_find_message_ascending_atomic`): префикс ленточной точки задаёт
    ленту точно (только она), без префикса — родословная агента вверх в пределах комнаты; ближайший — свежие сообщения
    раньше старых, своя лента раньше предков."""
    name, start, options = file_id, tool_activity.emitter_id, SearchOptions()
    if file_id.startswith(FEED_PREFIX):
        name, options = file_id[len(FEED_PREFIX):], SearchOptions(stop_at_start=True)
    else:
        for prefix in OWN_PREFIXES:
            if file_id.startswith(prefix):
                name, start, options = file_id[len(prefix):], tool_activity.id, SearchOptions(stop_at_start=True)
                break
    if not name:
        return None
    predicate = MessagePredicate(chunk_name=name)
    found = ctx.kernel_find_message_ascending_atomic(start, predicate, options)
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
