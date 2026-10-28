# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`get_alive_parent_id` / `get_alive_parent_id_interroom` (решение архитектора 27.10): id ближайшего живого предка
вызвавшего. Писать ему — `send_message` / `send_message_interroom`; куда можно писать, решают права (ограничение «мой
предок»), отдельных тулов «написать родителю» нет.

По родословной от ближайшей карточки — первый живой, подходящий по флагам (по умолчанию — агент). Внутрикомнатный
тул границу комнаты не пересекает. Межкомнатный — поднимается сквозь комнаты этого мира, выше верха мира — запросом
`basic_tools.find_parent` миру-родителю (у ребёнка комната заказана родителем без эмиттера: родителя знает только мир
выше)."""
from kernel.channels import RequestError
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import argument, find, is_agent, is_tool_or_room, kind_of, me, parse_flag, parse_positive

FIND_PARENT_KIND = 'basic_tools.find_parent'


def nearest_ancestor(cards, *, agents, tools, room_id=None):
    """Ближайший живой по родословной `cards` (снизу вверх), подходящий по флагам; `room_id` — только из этой комнаты;
    `None` — нет."""
    for card in reversed(cards):
        ancestor = find(card.activity_id)
        if ancestor is None or (room_id is not None and ancestor.room_id != room_id):
            continue
        if (agents and is_agent(ancestor)) or (tools and is_tool_or_room(ancestor)):
            return ancestor
    return None


def parent_across_rooms(cards, room_id, *, agents, tools):
    """Подъём сквозь комнаты этого мира: родословная ядра обрывается на границе комнаты (у корня она пуста, горизонт
    — 030), поэтому после `cards` — родословная самой комнаты `room_id` (её эмиттер и выше), затем следующей наружу.
    → `(предок, None)` либо `(None, верхняя комната мира)`: у главной комнаты и у заказанной родителем эмиттера нет."""
    while True:
        found = nearest_ancestor(cards, agents=agents, tools=tools)
        if found is not None:
            return found, None
        room = find(room_id)
        if room is None or room.emitter_id is None:
            return None, room_id
        cards, room_id = room.lineage, room.room_id


def _flags(agents, tools):
    """Флаги «кто подходит в предки» → `(агенты, тулы, отказ | None)`."""
    agents_flag, refusal = parse_flag('agents', agents, True)
    if refusal is not None:
        return None, None, refusal
    tools_flag, refusal = parse_flag('tools', tools, False)
    if refusal is not None:
        return None, None, refusal
    if not agents_flag and not tools_flag:
        return None, None, texts.refusal('no_flags')
    return agents_flag, tools_flag, None


def _found(activity):
    return texts.text('parent_found', parent=activity.id.value, kind=kind_of(activity))


async def get_alive_parent_id(agents=None, tools=None):
    me_activity = me()
    agents_flag, tools_flag, refusal = _flags(agents, tools)
    if refusal is not None:
        return refusal
    caller = find(me_activity.emitter_id)
    if caller is None:
        return texts.refusal('caller_gone')
    if not caller.lineage:
        return texts.refusal('no_parent')
    parent = nearest_ancestor(caller.lineage, agents=agents_flag, tools=tools_flag, room_id=caller.room_id)
    if parent is None:
        return texts.refusal('no_parent_kind')
    return _found(parent)


async def get_alive_parent_id_interroom(agents=None, tools=None, wait_ack_sec=None):
    me_activity = me()
    agents_flag, tools_flag, refusal = _flags(agents, tools)
    if refusal is not None:
        return refusal
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.interroom.reply_timeout_sec)
    if refusal is not None:
        return refusal
    caller = find(me_activity.emitter_id)
    if caller is None:
        return texts.refusal('caller_gone')
    parent, top = parent_across_rooms(caller.lineage, caller.room_id, agents=agents_flag, tools=tools_flag)
    if parent is not None:
        return _found(parent)
    payload = {'room': top.value, 'agents': agents_flag, 'tools': tools_flag}
    try:
        outcome = await state.CTX.kernel_request_module_async(FIND_PARENT_KIND, payload, scope='tree', deadline=seconds)
    except RequestError:
        return texts.refusal('no_parent_anywhere')
    for reply in outcome.replies.values():
        if isinstance(reply, dict) and reply.get('found'):
            return texts.text('parent_found', parent=reply['parent'], kind=reply['kind'])
    return texts.refusal('no_parent_anywhere')


FLAG_ARGUMENTS = (argument('agents', 'агентный предок подходит (по умолчанию true)',
                           'an agent ancestor qualifies (default true)', optional=True),
                  argument('tools', 'инструментальный предок подходит (по умолчанию false)',
                           'a tool ancestor qualifies (default false)', optional=True))
GET_ALIVE_PARENT_ID = dict(
    name='get_alive_parent_id',
    description={'ru': 'id твоего ближайшего живого предка внутри комнаты (по умолчанию — агента): кому писать '
                       'send_message с вопросом или отчётом.',
                 'en': 'The id of your nearest live ancestor inside the room (an agent by default): whom to write a '
                       'question or a report with send_message.'},
    arguments=FLAG_ARGUMENTS, required=True, default_timeout=95)
GET_ALIVE_PARENT_ID_INTERROOM = dict(
    name='get_alive_parent_id_interroom',
    description={'ru': 'id ближайшего живого предка сквозь границы комнат и миров — в том числе того, кто создал твою '
                       'комнату; писать ему — send_message_interroom.',
                 'en': 'The id of the nearest live ancestor across room and world boundaries — including whoever '
                       'created your room; write to it with send_message_interroom.'},
    arguments=FLAG_ARGUMENTS + (argument('wait_ack_sec', 'сколько секунд ждать ответов миров',
                                         'how many seconds to wait for the worlds to answer', optional=True),),
    required=False, external=True, meta=(('only_direct_resolution', True),), default_timeout=300)

TOOLS = ((GET_ALIVE_PARENT_ID, get_alive_parent_id), (GET_ALIVE_PARENT_ID_INTERROOM, get_alive_parent_id_interroom))
