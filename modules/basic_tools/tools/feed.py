# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Монтаж и поиск по ленте (арх §7, ТЗ 2.6 §2.7, §2.9): `edit_message` / `delete_message` и близнецы `_interroom`,
`search_feed`.

Монтаж — защита устройством: сообщение читается вместе с поколением, мета сверяется со списком защищённых ключей
(`[protected].meta_keys`, `only_if_empty` — только при нуле чанков), ядро зовётся с `expected_generation`; поколение
не совпало — честный отказ «перечитай», повтора нет. Близнецы: в своём мире — то же тело без границы комнаты; активности
нет — запрос модулю в другие миры под мировым локом (К-4)."""
from kernel.activities.errors import ActivityNotFoundError, MessageGenerationMismatchError, MessageNotFoundError
from kernel.activities.model import MERGE_KEEP
from kernel.channels import RequestError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.notifications import SEVERITY_INFO
from kernel.world_lock import WorldLockError, WorldLockTimeoutError
from modules.basic_tools import state
from modules.basic_tools.lib import texts, wildcards
from modules.basic_tools.lib.common import (argument, find, in_my_room, me, message_text, parse_id, parse_message_id,
                                            parse_positive)

GROUP = 'feed_editing'
OP_EDIT = 'edit'
OP_DELETE = 'delete'
REQUEST_KIND = 'basic_tools.edit'
MODE_PLAIN, MODE_NOCASE, MODE_WILDCARD = 'plain', 'nocase', 'wildcard'
MODES = (MODE_PLAIN, MODE_NOCASE, MODE_WILDCARD)
#: Порция снимка ленты для поиска: между порциями тело уступает паузе мира.
SEARCH_BATCH = 199


def protected_key(message):
    """Имя защищённого ключа меты сообщения либо `None`."""
    chunks = len(message.chunks_non_atomic())
    for key, only_if_empty in state.PROTECTED:
        found, _ = message.meta.find_visible(key)
        if found and (not only_if_empty or chunks == 0):
            return key
    return None


def edit_local(activity, message_id, op, text, chunks):
    """Монтаж в своём мире: `(исполнено, текст ответа)`. Зовут тела и обработчик запроса дальней ступени."""
    ctx = state.CTX
    try:
        message = ctx.kernel_get_message_atomic(activity.id, message_id)
    except (MessageNotFoundError, ActivityNotFoundError):
        return False, texts.refusal('no_message', target=activity.id.value, message=message_id.value)
    generation = ctx.kernel_get_generation_atomic(message)
    key = protected_key(message)
    if key is not None:
        return False, texts.refusal('protected', key=key)
    try:
        if op == OP_DELETE:
            ctx.kernel_remove_message_atomic(activity.id, message_id, expected_generation=generation)
            return True, texts.text('removed', message=message_id.value)
        parts = ((TextChunk(text),) if text else ()) + tuple(chunks or ())
        ctx.kernel_replace_message_content_atomic(activity.id, message_id, Message(parts), MERGE_KEEP,
                                                  expected_generation=generation)
        return True, texts.text('replaced', message=message_id.value)
    except MessageGenerationMismatchError:
        return False, texts.refusal('generation_changed')
    except (MessageNotFoundError, ActivityNotFoundError):
        return False, texts.refusal('no_message', target=activity.id.value, message=message_id.value)


async def edit_remote(activity_id, message_id, op, text, chunks):
    """Ступень 2 близнецов: грант мирового лока → один запрос `basic_tools.edit` охвата `tree` (мир активности заранее
    неизвестен — вердикт 19.10): исполняет тот мир, у которого активность нашлась, остальные отвечают «не у нас»."""
    ctx = state.CTX
    seconds = state.SETTINGS.interroom.reply_timeout_sec
    try:
        token = await ctx.kernel_world_lock_acquire_async(seconds)
    except WorldLockTimeoutError:
        return texts.refusal('tree_busy', seconds=seconds)
    try:
        payload = {'op': op, 'activity': activity_id.value, 'message': message_id.value, 'text': text or '',
                   'chunks': tuple(chunks or ())}
        try:
            outcome = await ctx.kernel_request_module_async(REQUEST_KIND, payload, scope='tree', deadline=seconds)
        except RequestError as error:
            return texts.refusal('request_refused', error=error)
    finally:
        try:
            await ctx.kernel_world_lock_release_async(token)
        except WorldLockError:
            pass        # грант протух по дедлайну операции — арбитр уже отдал его дальше, нам нечего отпускать
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'basic_tools.cross_edit_locked',
                             f'{op} {message_id.value} в {activity_id.value} под мировым локом')
    for reply in outcome.replies.values():
        if isinstance(reply, dict) and reply.get('found'):
            return reply.get('text', '')
    unanswered = len(outcome.missing) + outcome.pending
    if unanswered:
        return texts.refusal('world_unanswered', target=activity_id.value, count=unanswered)
    return texts.refusal('not_anywhere', target=activity_id.value)


async def _edit_impl(activity_id, message_id, text, chunks, *, op, interroom):
    me_activity = me()
    target_id, refusal = parse_id(activity_id)
    if refusal is not None:
        return refusal
    mid, refusal = parse_message_id(message_id)
    if refusal is not None:
        return refusal
    if op == OP_EDIT and not text and not chunks:
        return texts.refusal('no_content')
    activity = find(target_id)
    if activity is None:
        if interroom:
            return await edit_remote(target_id, mid, op, text, chunks)
        return texts.refusal('gone', target=target_id.value)
    if not interroom and not in_my_room(me_activity, activity) and activity.id != me_activity.room_id \
            and activity.id != me_activity.id:
        return texts.refusal('outside', target=target_id.value)
    return edit_local(activity, mid, op, text, chunks)[1]


async def edit_message(activity_id, message_id, text=None, chunks=()):
    return await _edit_impl(activity_id, message_id, text, chunks, op=OP_EDIT, interroom=False)


async def delete_message(activity_id, message_id):
    return await _edit_impl(activity_id, message_id, None, (), op=OP_DELETE, interroom=False)


async def edit_message_interroom(activity_id, message_id, text=None, chunks=()):
    return await _edit_impl(activity_id, message_id, text, chunks, op=OP_EDIT, interroom=True)


async def delete_message_interroom(activity_id, message_id):
    return await _edit_impl(activity_id, message_id, None, (), op=OP_DELETE, interroom=True)


ACTIVITY_ARGUMENT = argument('activity_id', 'активность своей комнаты', 'an activity of your room')
ANY_ACTIVITY_ARGUMENT = argument('activity_id', 'активность любой комнаты любого мира', 'an activity of any room of any world')
MESSAGE_ARGUMENT = argument('message_id', 'id сообщения', 'message id')
NEW_TEXT = argument('text', 'новый текст', 'new text', optional=True)
NEW_CHUNKS = argument('chunks', 'новые вложения', 'new attachments', kind='chunks', optional=True)

EDIT_MESSAGE = dict(
    name='edit_message',
    description={'ru': 'Заменить содержимое сообщения в ленте активности своей комнаты; системные и защищённые '
                       'сообщения не правятся.',
                 'en': 'Replace the content of a message in the feed of an activity of your room; system and protected '
                       'messages are not editable.'},
    arguments=(ACTIVITY_ARGUMENT, MESSAGE_ARGUMENT, NEW_TEXT, NEW_CHUNKS), required=False, group=GROUP, default_timeout=95)
DELETE_MESSAGE = dict(
    name='delete_message',
    description={'ru': 'Удалить сообщение из ленты активности своей комнаты; защищённые сообщения не удаляются.',
                 'en': 'Remove a message from the feed of an activity of your room; protected messages are not removable.'},
    arguments=(ACTIVITY_ARGUMENT, MESSAGE_ARGUMENT), required=False, group=GROUP, default_timeout=95)
# CANON-QUESTION: арх §7 — у близнецов «внешнее взаимодействие: нет (свой мир или мировой лок)», но дверь ядра
# `kernel_request_module_async` (как и рассылка) ведёт в акты потоков каналов и без флага внешнего взаимодействия у тула
# отказывает (`ActNotAllowedError`, стенд на процессах); в другой мир близнецы не достают, пока архитектор не решит.
EDIT_MESSAGE_INTERROOM = dict(
    name='edit_message_interroom',
    description={'ru': 'Межкомнатный близнец edit_message: сообщение в ленте активности любой комнаты любого мира.',
                 'en': 'Inter-room twin of edit_message: a message in the feed of an activity of any room of any world.'},
    arguments=(ANY_ACTIVITY_ARGUMENT, MESSAGE_ARGUMENT, NEW_TEXT, NEW_CHUNKS), required=False, group=GROUP,
    meta=(('only_direct_resolution', True),), default_timeout=300)
DELETE_MESSAGE_INTERROOM = dict(
    name='delete_message_interroom',
    description={'ru': 'Межкомнатный близнец delete_message: сообщение в ленте активности любой комнаты любого мира.',
                 'en': 'Inter-room twin of delete_message: a message in the feed of an activity of any room of any world.'},
    arguments=(ANY_ACTIVITY_ARGUMENT, MESSAGE_ARGUMENT), required=False, group=GROUP,
    meta=(('only_direct_resolution', True),), default_timeout=300)


# --- search_feed ---

def searchable_text(snapshot):
    """Текст сообщения для поиска: текстовые чанки и видимые имена бинарных (В15)."""
    parts = []
    for chunk in snapshot.chunks:
        parts.append(chunk.text if hasattr(chunk, 'text') else str(getattr(chunk, 'visible_name', '')))
    return ''.join(parts)


def match(text, query, mode):
    """Позиция совпадения либо -1."""
    if mode == MODE_PLAIN:
        return text.find(query)
    if mode == MODE_NOCASE:
        return text.casefold().find(query.casefold())
    return 0 if wildcards.matches(query, text, case_sensitive=False) else -1


async def search_feed(query, activity_id=None, mode=None, author=None, max_results=None):
    me_activity = me()
    settings = state.SETTINGS.search
    mode = (mode or MODE_NOCASE).strip().casefold()
    if mode not in MODES:
        return texts.refusal('bad_mode')
    if not isinstance(query, str) or not query:
        return texts.refusal('no_content')
    if len(query) > settings.max_query_length:
        return texts.refusal('query_too_long', limit=settings.max_query_length)
    limit, refusal = parse_positive('max_results', max_results, settings.max_results)
    if refusal is not None:
        return refusal
    limit = min(int(limit), settings.max_results)
    if activity_id is None or str(activity_id).strip() == '':
        target = me_activity.emitter_id
        activity = find(target) if target is not None else me_activity
    else:
        target, refusal = parse_id(activity_id)
        if refusal is not None:
            return refusal
        activity = find(target)
    if activity is None:
        return texts.refusal('gone', target=str(activity_id))
    if not in_my_room(me_activity, activity) and activity.id != me_activity.id:
        return texts.refusal('outside', target=activity.id.value)
    author_id = None
    if author:
        author_id, refusal = parse_id(author)
        if refusal is not None:
            return refusal
    lines, start, overflow = [], 0, False
    while True:
        snapshot = state.CTX.kernel_get_feed_snapshot_non_atomic(activity.id, start, SEARCH_BATCH)
        for message in snapshot.messages:
            if author_id is not None and message.author != author_id:
                continue
            text = searchable_text(message)
            position = match(text, query, mode)
            if position < 0:
                continue
            if len(lines) >= limit:
                overflow = True
                break
            left = max(0, position - settings.context_chars)
            right = min(len(text), position + len(query) + settings.context_chars)
            fragment = ('…' if left else '') + text[left:right].replace('\n', ' ') + ('…' if right < len(text) else '')
            who = message.author.value if hasattr(message.author, 'value') else str(message.author)
            lines.append(f'{message.id.value} | {who} | {position} | {fragment}')
        if overflow or len(snapshot.messages) < SEARCH_BATCH:
            break
        start += SEARCH_BATCH
        await state.CTX.kernel_wait_world_resumed_async()
    if not lines:
        return texts.text('no_matches')
    more = texts.text('matches_more', limit=limit) if overflow else ''
    return '\n'.join([texts.text('matches', count=len(lines), more=more)] + lines)


SEARCH_FEED = dict(
    name='search_feed',
    description={'ru': 'Поиск по ленте активности своей комнаты (по умолчанию — по своей): подстрока с учётом регистра '
                       '(plain), без учёта (nocase) или шаблон со * и ? (wildcard); ответ — id сообщения, автор, '
                       'позиция, фрагмент.',
                 'en': 'Search the feed of an activity of your room (your own by default): case-sensitive substring '
                       '(plain), case-insensitive (nocase) or a pattern with * and ? (wildcard); the answer lists '
                       'message id, author, position, fragment.'},
    arguments=(argument('query', 'строка или шаблон', 'string or pattern'),
               argument('activity_id', 'где искать; по умолчанию — своя лента', 'where to search; own feed by default',
                        optional=True),
               argument('mode', 'plain / nocase / wildcard; по умолчанию nocase', 'plain / nocase / wildcard; default nocase',
                        optional=True),
               argument('author', 'id автора — фильтр', 'author id — a filter', optional=True),
               argument('max_results', 'потолок совпадений', 'ceiling of matches', optional=True)),
    required=False, group=GROUP, default_timeout=190)

TOOLS = ((SEARCH_FEED, search_feed), (EDIT_MESSAGE, edit_message), (DELETE_MESSAGE, delete_message),
         (EDIT_MESSAGE_INTERROOM, edit_message_interroom), (DELETE_MESSAGE_INTERROOM, delete_message_interroom))

__all__ = ('TOOLS', 'edit_local', 'REQUEST_KIND', 'OP_EDIT', 'OP_DELETE', 'message_text')
