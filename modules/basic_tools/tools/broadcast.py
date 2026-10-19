# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рассылки `send_to_all` / `send_to_all_interroom` (арх §7, ТЗ 2.6 §2.5): адресаты — агенты своей комнаты и агентные
комнаты в ней (жильцы — одной дверью потомков комнаты, К-5); доставка всем и отметка — одной операцией. Межкомнатная
— с заходом во вложенные комнаты своего мира и волной `deliver_all` в чужие миры; `outside_too` — от верхней комнаты
и по всему дереву."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.channels import BroadcastNoChannelsError
from kernel.entities.activity import RoomActivity
from kernel.entities.identifiers import AgentActivityId
from modules.basic_tools import state
from modules.basic_tools.lib import texts
from modules.basic_tools.lib.common import argument, find, is_agent, mark, me, own_marks, parse_flag, parse_positive
from modules.basic_tools.tools import waves
from modules.basic_tools.tools.deliver import CHUNKS_ARGUMENT, TEXT_ARGUMENT, build_message, content_allowed


def recipients_of_room(room_id, *, exclude, descend):
    """Агенты комнаты и (без спуска) агентные комнаты в ней; со спуском — агенты вложенных локальных комнат вместо
    самих комнат. Удалённая комната (тело в другом процессе) при спуске — адресат волны, не наш."""
    out = []
    for activity_id in state.CTX.kernel_get_descendants_atomic(room_id):
        activity = find(activity_id)
        if activity is None or activity.id == exclude:
            continue
        if isinstance(activity, RoomActivity):
            root = find(activity.root_id)
            if descend:
                if root is not None:
                    out.extend(recipients_of_room(activity.id, exclude=exclude, descend=True))
            elif isinstance(activity.root_id, AgentActivityId):
                out.append(activity)
        elif is_agent(activity):
            out.append(activity)
    return out


def deliver_all(me_activity, recipients, text, chunks):
    """Сообщения всем адресатам и отметка в свою ленту — одной операцией; вернуть id сообщений либо текст отказа."""
    if not recipients:
        return None, texts.text('nobody')
    pairs = tuple((recipient.id, build_message(me_activity.emitter_id, text, chunks)) for recipient in recipients)
    note = mark(me_activity, texts.text('mark_delivered_all', count=len(recipients)))
    try:
        ids = state.CTX.kernel_add_multi_messages_atomic(pairs + ((me_activity.id, note),))
    except ActivityNotFoundError:
        return None, texts.refusal('gone', target='?')
    return ids[:-1], None


async def send_to_all(text=None, chunks=()):
    me_activity = me()
    if own_marks(me_activity):
        return texts.text('delivered_before')
    if not text and not chunks:
        return texts.refusal('no_content')
    if not content_allowed():
        return texts.refusal('content_check_unavailable')
    recipients = recipients_of_room(me_activity.room_id, exclude=me_activity.emitter_id, descend=False)
    ids, refusal = deliver_all(me_activity, recipients, text, chunks)
    if refusal is not None:
        return refusal
    return texts.text('delivered_all', count=len(recipients), targets=', '.join(r.id.value for r in recipients))


SEND_TO_ALL = dict(
    name='send_to_all',
    description={'ru': 'Написать всем агентам своей комнаты (и агентным комнатам в ней) от твоего имени; тулам не пишет.',
                 'en': 'Write to all agents of your room (and agent rooms in it) on your behalf; tools are not written to.'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT), required=False, default_timeout=95)


async def send_to_all_interroom(text=None, chunks=(), outside_too=None, wait_ack_sec=None):
    me_activity = me()
    outside, refusal = parse_flag('outside_too', outside_too, False)
    if refusal is not None:
        return refusal
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.wave.ack_timeout_sec)
    if refusal is not None:
        return refusal
    if not text and not chunks:
        return texts.refusal('no_content')
    if not content_allowed():
        return texts.refusal('content_check_unavailable')
    if waves.payload_too_big(text, chunks):
        return texts.refusal('payload_too_big', limit=state.SETTINGS.wave.max_payload_mb)
    start_room = me_activity.room_id
    if outside:
        top = state.CTX.kernel_find_top_room_atomic(me_activity.id)
        if top is not None:
            start_room = top[0]
    recipients = recipients_of_room(start_room, exclude=me_activity.emitter_id, descend=True)
    local = len(recipients)
    if recipients:
        pairs = tuple((recipient.id, build_message(me_activity.emitter_id, text, chunks)) for recipient in recipients)
        try:
            state.CTX.kernel_add_multi_messages_atomic(pairs)
        except ActivityNotFoundError:
            local = 0
    box = waves.open_box()
    try:
        payload = waves.deliver_all_payload(box.guid, me_activity.emitter_id, text, chunks, outside)
        try:
            await state.CTX.kernel_broadcast_async(waves.KIND_DELIVER_ALL, payload, timeout_sec=seconds)
        except BroadcastNoChannelsError:
            return texts.text('delivered_all_worlds', local=local, worlds=texts.text('none'))
        acks = await box.wait_all(seconds)
    finally:
        waves.close_box(box)
    if not acks:
        return texts.text('delivered_all_worlds', local=local, worlds=texts.text('world_silent', seconds=seconds))
    worlds = '; '.join(f'{world}: {len(delivered)}' for world, delivered in acks)
    return texts.text('delivered_all_worlds', local=local, worlds=worlds)


SEND_TO_ALL_INTERROOM = dict(
    name='send_to_all_interroom',
    description={'ru': 'Написать всем агентам своей комнаты и всех вложенных комнат на любую глубину, в любых '
                       'процессах; outside_too — по всему дереву миров.',
                 'en': 'Write to all agents of your room and of all nested rooms at any depth, in any processes; '
                       'outside_too — across the whole tree of worlds.'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT,
               argument('outside_too', 'true — волна по всему дереву миров, от самой верхней комнаты',
                        'true — a wave across the whole tree of worlds, from the topmost room', optional=True),
               argument('wait_ack_sec', 'сколько секунд собирать подтверждения', 'how many seconds to collect acknowledgements',
                        optional=True)),
    required=False, external=True, meta=(('only_direct_resolution', True),), default_timeout=300)

TOOLS = ((SEND_TO_ALL, send_to_all), (SEND_TO_ALL_INTERROOM, send_to_all_interroom))
