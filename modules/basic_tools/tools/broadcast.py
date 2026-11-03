# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рассылки `send_to_all` / `send_to_all_interroom` (арх §7, ТЗ 2.6 §2.5): адресаты — агенты своей комнаты и агентные
комнаты в ней (жильцы — одной дверью потомков комнаты, К-5); доставка всем и отметка — одной операцией. Межкомнатная
— с заходом во вложенные комнаты своего мира и запросом `basic_tools.deliver_all` слоем запросов ядра в чужие миры
(своих волн и подтверждений нет). Без `outside_too` — адресные запросы охвата `world` мирам удалённых комнат,
вложенных в свою комнату (адресат — id комнаты, в идентичность мира его переводит ядро — вердикт 19.10); каждый такой
мир так же спрашивает миры своих вложенных комнат. С `outside_too` — от верхней комнаты и один запрос охвата `tree`."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.channels import RequestError
from kernel.channels.errors import NoRouteError
from kernel.entities.activity import ISOLATION_LOCAL, RoomActivity
from kernel.entities.identifiers import AgentActivityId
from kernel.notifications import SEVERITY_INFO
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import argument, find, is_agent, mark, me, own_marks, parse_flag, parse_positive
from modules.basic_tools.tools.deliver import CHUNKS_ARGUMENT, TEXT_ARGUMENT, build_message, sender_hidden

DELIVER_ALL_KIND = 'basic_tools.deliver_all'


def remote_rooms_of(room_id):
    """Удалённые комнаты (тело в другом процессе или контейнере), вложенные в комнату на любую глубину её мира — их
    id и есть адреса запросов охвата `world`."""
    out = []
    for activity_id in state.CTX.kernel_get_descendants_atomic(room_id):
        activity = find(activity_id)
        if isinstance(activity, RoomActivity) and activity.isolation != ISOLATION_LOCAL:
            out.append(activity.id)
    return tuple(out)


def deliver_all_payload(author_id, text, chunks, *, nested):
    """Нагрузка запроса рассылки: автор текстом, содержимое, `nested` — мир-адресат так же спрашивает миры своих
    вложенных удалённых комнат (адресная рассылка вглубь); при рассылке всему дереву — `False`; `hidden` — флаг
    `inference.hide_from` автора (в дальнем мире его активности нет)."""
    return {'author': author_id.value, 'text': text or '', 'chunks': tuple(chunks or ()), 'nested': bool(nested),
            'hidden': sender_hidden(author_id)}


async def request_nested_worlds(payload, seconds, rooms):
    """Адресные запросы `basic_tools.deliver_all` мирам удалённых комнат `rooms` (по одному, срок — каждому) → сводка
    текстом; комната ещё не доложилась о своём мире — она среди молчавших; нагрузка не по 078 — `RequestError`."""
    parts = []
    silent = []
    for room_id in rooms:
        try:
            outcome = await state.CTX.kernel_request_module_async(DELIVER_ALL_KIND, payload, scope='world',
                                                                 target=room_id, deadline=seconds)
        except NoRouteError:
            silent.append(room_id.value)
            continue
        report, unanswered = worlds_report(outcome)
        parts.append(report)
        silent.extend(unanswered)
    return finish_report(parts, silent, seconds)


async def request_tree(payload, seconds):
    """Один запрос `basic_tools.deliver_all` всему дереву миров (`outside_too`) → сводка текстом."""
    outcome = await state.CTX.kernel_request_module_async(DELIVER_ALL_KIND, payload, scope='tree', deadline=seconds)
    report, silent = worlds_report(outcome)
    return finish_report([report], silent, seconds)


def worlds_report(outcome):
    """Ответы миров → (текст доставок по мирам, включая их вложенные; перечень молчавших к сроку)."""
    parts = []
    for world, reply in outcome.replies.items():
        name = world.text if hasattr(world, 'text') else str(world)
        if isinstance(reply, dict):
            parts.append(texts.text('world_count', world=name, count=len(reply.get('delivered') or ())))
            if reply.get('worlds'):
                parts.append(reply['worlds'])
        else:
            parts.append(texts.text('world_count', world=name, count=str(reply)))
    silent = [str(source) for source in outcome.missing] + ([f'+{outcome.pending}'] if outcome.pending else [])
    return '; '.join(parts), silent


def finish_report(parts, silent, seconds):
    """Сводка целиком: доставки по мирам и, если кто-то молчал, перечень с INFO `basic_tools.delivery_timeout`."""
    parts = [part for part in parts if part]
    if silent:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'basic_tools.delivery_timeout',
                                       f'рассылка: к сроку {seconds} с не ответили {", ".join(silent)}')
        parts.append(texts.text('worlds_unanswered', seconds=seconds, silent=', '.join(silent)))
    return '; '.join(parts)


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
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.interroom.reply_timeout_sec)
    if refusal is not None:
        return refusal
    if not text and not chunks:
        return texts.refusal('no_content')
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
    try:
        if outside:
            report = await request_tree(deliver_all_payload(me_activity.emitter_id, text, chunks, nested=False), seconds)
        else:
            rooms = remote_rooms_of(start_room)
            report = await request_nested_worlds(deliver_all_payload(me_activity.emitter_id, text, chunks, nested=True),
                                                 seconds, rooms) if rooms else ''
    except RequestError as error:
        return texts.text('delivered_all_worlds', local=local, worlds=texts.refusal('request_refused', error=error))
    return texts.text('delivered_all_worlds', local=local, worlds=report or texts.text('no_other_worlds'))


SEND_TO_ALL_INTERROOM = dict(
    name='send_to_all_interroom',
    description={'ru': 'Написать всем агентам своей комнаты и всех вложенных комнат на любую глубину, в любых '
                       'процессах; outside_too — по всему дереву миров.',
                 'en': 'Write to all agents of your room and of all nested rooms at any depth, in any processes; '
                       'outside_too — across the whole tree of worlds.'},
    arguments=(TEXT_ARGUMENT, CHUNKS_ARGUMENT,
               argument('outside_too', 'true — по всему дереву миров, от самой верхней комнаты',
                        'true — across the whole tree of worlds, from the topmost room', optional=True),
               argument('wait_ack_sec', 'сколько секунд ждать ответов миров', 'how many seconds to wait for the worlds to answer',
                        optional=True)),
    required=False, external=True, meta=(('only_direct_resolution', True),), default_timeout=300)

TOOLS = ((SEND_TO_ALL, send_to_all), (SEND_TO_ALL_INTERROOM, send_to_all_interroom))
