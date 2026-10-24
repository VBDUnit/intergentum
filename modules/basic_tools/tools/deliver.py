# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая доставка (арх §7, ТЗ 2.6 §2.3) и тулы на ней: `send_message`, `send_message_interroom`, `cancel_wait`,
`send_to_parent` / `_agent` / `_tool`, `send_to_descendant`.

Доставка — одна функция: сообщение от имени вызвавшего (автор — эмиттер тула) с ровно `import=activity`, отметка
`tool_state` в собственную ленту, обе одной атомарной операцией (`kernel_add_multi_messages_atomic`) — либо обе, либо
ни одной; смерть адресата между проверкой и вставкой ловит сама операция. Отказы по вине вызвавшего — текстом ответа,
исключение — только баг тела. Проверки содержимого у модуля нет (вердикт 19.10): модуль безопасности, когда появится,
накладывает вето синхронным обработчиком события «перед» добавления сообщения — базовые тулы о нём не знают."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.channels import RequestError
from kernel.entities.activity import ToolActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import (MODULE, OPERATOR_KEY, argument, find, in_my_room, is_agent, is_tool_or_room,
                                            kind_of, mark, me, message_text, own_marks, parse_flag, parse_id,
                                            parse_positive)

WAIT_TOOLS = ('wait_activity', 'wait_agent', 'wait_tool')
DELIVER_KIND = 'basic_tools.deliver'
DELIVER_PARENT_KIND = 'basic_tools.deliver_parent'
CANCEL_WORD = '/cancel'
IMPORT_KEY = 'import'
IMPORT_VALUE = 'activity'

TEXT_ARGUMENT = argument('text', 'текст сообщения', 'message text', optional=True)
CHUNKS_ARGUMENT = argument('chunks', 'вложения — чанки из ленты и родословной внутри комнаты',
                           'attachments — chunks from the feed and lineage inside the room', kind='chunks', optional=True)


def build_message(author_id, text, chunks):
    """Сообщение доставки: текст и/или чанки по ссылке, автор — явно, мета — ровно `import=activity`."""
    parts = ((TextChunk(text),) if text else ()) + tuple(chunks or ())
    message = Message(parts, author=author_id)
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, IMPORT_VALUE)
    return message


def deliver(me_activity, target, text, chunks, *, extra_meta=()):
    """Доставить `target` от имени вызвавшего и отметить в своей ленте одной операцией → `(id сообщения, None)` либо
    `(None, текст отказа)`."""
    if not text and not chunks:
        return None, texts.refusal('no_content')
    message = build_message(me_activity.emitter_id, text, chunks)
    for area, key, value in extra_meta:
        message.meta.set(area, key, value)
    note = mark(me_activity, texts.text('mark_delivered', target=target.id.value, message='…'))
    try:
        ids = state.CTX.kernel_add_multi_messages_atomic(((target.id, message), (me_activity.id, note)))
    except ActivityNotFoundError:
        return None, texts.refusal('gone', target=target.id.value)
    return ids[0], None


def delivered_before(me_activity):
    """Рестарт со сверкой (арх §7): отметка в собственной ленте есть — доставка состоялась, повтора нет."""
    return bool(own_marks(me_activity))


def resolve_target(me_activity, target_text, *, check_room=True):
    """Адресат по тексту id: живой, в своей комнате (если проверяется) → `(активность, None)` / `(None, отказ)`."""
    target_id, refusal = parse_id(target_text)
    if refusal is not None:
        return None, refusal
    target = find(target_id)
    if target is None:
        return None, texts.refusal('gone', target=target_id.value)
    if check_room and not in_my_room(me_activity, target):
        return None, texts.refusal('outside', target=target_id.value)
    return target, None


# --- send_message ---

async def send_message(target_activity_id, text=None, chunks=()):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    target, refusal = resolve_target(me_activity, target_activity_id)
    if refusal is not None:
        return refusal
    message_id, refusal = deliver(me_activity, target, text, chunks)
    if refusal is not None:
        return refusal
    return texts.text('delivered', target=target.id.value, message=message_id.value)


SEND_MESSAGE = dict(
    name='send_message',
    description={'ru': 'Написать сообщение в ленту другой активности своей комнаты от твоего имени. Адресат вне комнаты '
                       '— отказ (это территория тулов _interroom).',
                 'en': 'Write a message into the feed of another activity of your room on your behalf. A target outside '
                       'the room is refused (that is the territory of the _interroom tools).'},
    arguments=(argument('target_activity_id', 'id живой активности своей комнаты', 'id of a live activity of your room'),
               TEXT_ARGUMENT, CHUNKS_ARGUMENT),
    required=True, default_timeout=95)


# --- send_message_interroom ---

def deliver_payload(target_id, author_id, text, chunks):
    """Нагрузка запроса `basic_tools.deliver`: адресат и автор текстом, содержимое (чанки едут телами в 078)."""
    return {'target': target_id.value, 'author': author_id.value, 'text': text or '', 'chunks': tuple(chunks or ())}


def delivery_answer(outcome, target_id, seconds):
    """Ответ тула по переписи ответов миров: доставлено в мире X / ни в одном мире / к сроку ответили не все."""
    errors = []
    for world, reply in outcome.replies.items():
        name = world.text if hasattr(world, 'text') else str(world)
        if isinstance(reply, dict) and reply.get('found'):
            return texts.text('delivered_world', world=name, details=f'{target_id.value}:{reply.get("message")}')
        if not isinstance(reply, dict):
            errors.append(texts.text('world_error', world=name, error=reply))
    if errors:
        return texts.refusal('not_anywhere', target=target_id.value) + '; ' + '; '.join(errors)
    silent = [str(source) for source in outcome.missing] + ([f'+{outcome.pending}'] if outcome.pending else [])
    if silent:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'basic_tools.delivery_timeout',
                                       f'доставка {target_id.value}: к сроку {seconds} с не ответили {", ".join(silent)}')
        return texts.text('worlds_silent', target=target_id.value, seconds=seconds, silent=', '.join(silent))
    return texts.refusal('not_anywhere', target=target_id.value)


async def send_message_interroom(target_activity_id, text=None, chunks=(), wait_ack_sec=None):
    me_activity = me()
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.interroom.reply_timeout_sec)
    if refusal is not None:
        return refusal
    if not text and not chunks:
        return texts.refusal('no_content')
    target_id, refusal = parse_id(target_activity_id)
    if refusal is not None:
        return refusal
    target = find(target_id)
    if target is not None:
        message_id, refusal = deliver(me_activity, target, text, chunks)
        if refusal is not None:
            return refusal
        return texts.text('delivered_local', target=target.id.value, message=message_id.value)
    try:
        outcome = await state.CTX.kernel_request_module_async(DELIVER_KIND, deliver_payload(target_id, me_activity.emitter_id,
                                                                                            text, chunks),
                                                              scope='tree', deadline=seconds)
    except RequestError as error:
        return texts.refusal('request_refused', error=error)
    return delivery_answer(outcome, target_id, seconds)


SEND_MESSAGE_INTERROOM = dict(
    name='send_message_interroom',
    description={'ru': 'Межкомнатная отправка: сообщение активности любой комнаты любого мира дерева от твоего имени; '
                       'ответ — по переписи ответов миров.',
                 'en': 'Inter-room send: a message to an activity of any room of any world of the tree on your behalf; '
                       'the answer follows the census of the worlds\' replies.'},
    arguments=(argument('target_activity_id', 'id активности в любом мире дерева', 'id of an activity in any world of the tree'),
               TEXT_ARGUMENT, CHUNKS_ARGUMENT,
               argument('wait_ack_sec', 'сколько секунд ждать ответов миров о доставке',
                        'how many seconds to wait for the worlds to answer about the delivery', optional=True)),
    required=False, external=True, meta=(('only_direct_resolution', True),), default_timeout=300)


# --- cancel_wait ---

def waits_of(me_activity, target):
    """Ожидания этого модуля, которым адресована отмена: сам адресат-ожидание либо все живые ожидания комнаты,
    вызванные адресатом (В16)."""
    if isinstance(target, ToolActivity) and target.tool_owner == MODULE and target.tool_name in WAIT_TOOLS:
        return (target,)
    out = []
    for running in state.CTX.kernel_get_running_tools_atomic():
        if running.owner != MODULE or running.tool_name not in WAIT_TOOLS or running.room_id != me_activity.room_id:
            continue
        waiting = find(running.activity_id)
        if waiting is not None and waiting.emitter_id == target.id:
            out.append(waiting)
    return tuple(out)


async def cancel_wait(target_activity_id, reason=None):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    target, refusal = resolve_target(me_activity, target_activity_id)
    if refusal is not None:
        return refusal
    waits = waits_of(me_activity, target)
    if not waits:
        return texts.refusal('not_a_wait', target=target.id.value)
    text = CANCEL_WORD + (f' {reason}' if reason else '')
    delivered = []
    for waiting in waits:
        message_id, refusal = deliver(me_activity, waiting, text, (), extra_meta=((AREA_SEMILOCAL, OPERATOR_KEY, True),))
        if refusal is not None:
            return refusal
        delivered.append(waiting.id.value)
    return texts.text('cancel_delivered', targets=', '.join(delivered))


CANCEL_WAIT = dict(
    name='cancel_wait',
    description={'ru': 'Прервать чужое ожидание (wait_activity / wait_agent / wait_tool) в своей комнате: по id самого '
                       'ожидания или по id вызвавшей его активности.',
                 'en': 'Interrupt another wait (wait_activity / wait_agent / wait_tool) in your room: by the id of the '
                       'wait itself or by the id of the activity that started it.'},
    arguments=(argument('target_activity_id', 'id ожидания или вызвавшего его', 'id of the wait or of its caller'),
               argument('reason', 'причина — уезжает в результат прерванного ожидания',
                        'reason — delivered into the result of the interrupted wait', optional=True)),
    required=True, default_timeout=95)


# --- send_to_parent ---

def nearest_ancestor(cards, *, to_agents, to_tools, room_id=None):
    """Ближайший живой по родословной `cards` (снизу вверх), подходящий по флагам; `room_id` — только из этой комнаты;
    `None` — нет."""
    for card in reversed(cards):
        ancestor = find(card.activity_id)
        if ancestor is None or (room_id is not None and ancestor.room_id != room_id):
            continue
        if (to_agents and is_agent(ancestor)) or (to_tools and is_tool_or_room(ancestor)):
            return ancestor
    return None


def parent_of(me_activity, *, to_agents, to_tools):
    """Ближайший живой предок по родословной внутри комнаты, подходящий по флагам; `None` — нет."""
    return nearest_ancestor(me_activity.lineage[:-1], to_agents=to_agents, to_tools=to_tools,
                            room_id=me_activity.room_id)


def parent_flags(to_agents, to_tools):
    """Флаги «кто подходит в родители» → `(агенты, тулы, отказ | None)`."""
    agents, refusal = parse_flag('to_agents', to_agents, True)
    if refusal is not None:
        return None, None, refusal
    tools, refusal = parse_flag('to_tools', to_tools, False)
    if refusal is not None:
        return None, None, refusal
    if not agents and not tools:
        return None, None, texts.refusal('no_flags')
    return agents, tools, None


async def _send_to_parent(text, chunks, to_agents, to_tools):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    agents, tools, refusal = parent_flags(to_agents, to_tools)
    if refusal is not None:
        return refusal
    if len(me_activity.lineage) <= 1:
        return texts.refusal('no_parent')
    parent = parent_of(me_activity, to_agents=agents, to_tools=tools)
    if parent is None:
        return texts.refusal('no_parent_kind')
    message_id, refusal = deliver(me_activity, parent, text, chunks)
    if refusal is not None:
        return refusal
    return texts.text('delivered', target=parent.id.value, message=message_id.value)


async def send_to_parent(text=None, chunks=(), to_agents=None, to_tools=None):
    return await _send_to_parent(text, chunks, to_agents, to_tools)


async def send_to_parent_agent(text=None, chunks=()):
    return await _send_to_parent(text, chunks, 'true', 'false')


async def send_to_parent_tool(text=None, chunks=()):
    return await _send_to_parent(text, chunks, 'false', 'true')


PARENT_DESCRIPTION = {'ru': 'Написать родителю — ближайшему живому предку внутри комнаты, подходящему по флагам '
                            '(инструментальный родитель может не читать свою ленту).',
                      'en': 'Write to the parent — the nearest live ancestor inside the room matching the flags '
                            '(a tool parent may not read its feed).'}
SEND_TO_PARENT = dict(
    name='send_to_parent', description=PARENT_DESCRIPTION,
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT,
               argument('to_agents', 'агентный предок подходит (по умолчанию true)', 'an agent ancestor qualifies (default true)',
                        optional=True),
               argument('to_tools', 'инструментальный предок подходит (по умолчанию false)',
                        'a tool ancestor qualifies (default false)', optional=True)),
    required=True, default_timeout=95)
SEND_TO_PARENT_AGENT = dict(
    name='send_to_parent_agent',
    description={'ru': 'Написать ближайшему живому агенту-предку внутри комнаты.',
                 'en': 'Write to the nearest live agent ancestor inside the room.'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT), required=True, default_timeout=95)
SEND_TO_PARENT_TOOL = dict(
    name='send_to_parent_tool',
    description={'ru': 'Написать ближайшему живому тулу-предку внутри комнаты (он может не читать свою ленту).',
                 'en': 'Write to the nearest live tool ancestor inside the room (it may not read its feed).'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT), required=True, default_timeout=95)


# --- send_to_parent_interroom ---

def parent_across_rooms(cards, room_id, *, to_agents, to_tools):
    """Подъём сквозь комнаты этого мира: родословная ядра обрывается на границе комнаты (у корня она пуста, горизонт
    — 030), поэтому после `cards` — родословная самой комнаты `room_id` (её эмиттер и выше), затем следующей наружу.
    → `(предок, None)` либо `(None, верхняя комната мира)`: у главной комнаты и у заказанной родителем эмиттера нет."""
    while True:
        found = nearest_ancestor(cards, to_agents=to_agents, to_tools=to_tools)
        if found is not None:
            return found, None
        room = find(room_id)
        if room is None or room.emitter_id is None:
            return None, room_id
        cards, room_id = room.lineage, room.room_id


async def send_to_parent_interroom(text=None, chunks=(), to_agents=None, to_tools=None, wait_ack_sec=None):
    """Родителю через границу комнаты (решение архитектора 23.10): в этом мире — подъёмом сквозь комнаты; дошли до
    верха мира — запрос `basic_tools.deliver_parent` миру, где живёт зеркало нашей верхней комнаты (у ребёнка комната
    заказана родителем без эмиттера и без внешней родословной — родителя знает только мир-родитель)."""
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    agents, tools, refusal = parent_flags(to_agents, to_tools)
    if refusal is not None:
        return refusal
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.interroom.reply_timeout_sec)
    if refusal is not None:
        return refusal
    if not text and not chunks:
        return texts.refusal('no_content')
    parent, top = parent_across_rooms(me_activity.lineage[:-1], me_activity.room_id, to_agents=agents, to_tools=tools)
    if parent is not None:
        message_id, refusal = deliver(me_activity, parent, text, chunks)
        if refusal is not None:
            return refusal
        return texts.text('delivered', target=parent.id.value, message=message_id.value)
    payload = {'room': top.value, 'author': me_activity.emitter_id.value,
               'text': text or '', 'chunks': tuple(chunks or ()), 'to_agents': agents, 'to_tools': tools}
    try:
        outcome = await state.CTX.kernel_request_module_async(DELIVER_PARENT_KIND, payload, scope='tree',
                                                              deadline=seconds)
    except RequestError:
        return texts.refusal('no_parent_anywhere')
    for reply in outcome.replies.values():
        if isinstance(reply, dict) and reply.get('found'):
            return texts.text('delivered', target=reply['target'], message=reply['message'])
    return texts.refusal('no_parent_anywhere')


SEND_TO_PARENT_INTERROOM = dict(
    name='send_to_parent_interroom',
    description={'ru': 'Написать родителю сквозь границу комнаты: ближайшему живому предку по флагам, в том числе тому, '
                       'кто создал твою комнату (и в другом мире).',
                 'en': 'Write to the parent across the room boundary: the nearest live ancestor matching the flags, '
                       'including whoever created your room (in another world too).'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT,
               argument('to_agents', 'агентный предок подходит (по умолчанию true)',
                        'an agent ancestor qualifies (default true)', optional=True),
               argument('to_tools', 'инструментальный предок подходит (по умолчанию false)',
                        'a tool ancestor qualifies (default false)', optional=True),
               argument('wait_ack_sec', 'сколько секунд ждать ответов миров о доставке',
                        'how many seconds to wait for the worlds to answer about the delivery', optional=True)),
    required=False, external=True, default_timeout=300)


# --- send_to_descendant ---

async def send_to_descendant(target_activity_id, text=None, chunks=()):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    target, refusal = resolve_target(me_activity, target_activity_id)
    if refusal is not None:
        return refusal
    caller = me_activity.emitter_id
    if target.id == caller or not any(card.activity_id == caller for card in target.lineage):
        return texts.refusal('not_descendant', target=target.id.value)
    message_id, refusal = deliver(me_activity, target, text, chunks)
    if refusal is not None:
        return refusal
    return texts.text('delivered', target=target.id.value, message=message_id.value)


SEND_TO_DESCENDANT = dict(
    name='send_to_descendant',
    description={'ru': 'Написать потомку любого поколения в своей комнате (в его родословной есть ты).',
                 'en': 'Write to a descendant of any generation in your room (you are in its lineage).'},
    arguments=(argument('target_activity_id', 'id живого потомка в своей комнате', 'id of a live descendant in your room'),
               TEXT_ARGUMENT, CHUNKS_ARGUMENT),
    required=True, default_timeout=95)

TOOLS = ((SEND_MESSAGE, send_message), (SEND_MESSAGE_INTERROOM, send_message_interroom), (CANCEL_WAIT, cancel_wait),
         (SEND_TO_PARENT, send_to_parent), (SEND_TO_PARENT_AGENT, send_to_parent_agent),
         (SEND_TO_PARENT_TOOL, send_to_parent_tool), (SEND_TO_PARENT_INTERROOM, send_to_parent_interroom),
         (SEND_TO_DESCENDANT, send_to_descendant))

__all__ = ('TOOLS', 'deliver', 'build_message', 'kind_of', 'message_text')
