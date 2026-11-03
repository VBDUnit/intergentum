# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики запросов `basic_tools.deliver`, `basic_tools.deliver_all` и `basic_tools.find_parent` (арх §16, ТЗ 2.6
§2.4–§2.5; решение архитектора 27.10): межкомнатная отправка письма, рассылка и поиск предка в этом мире. Ответы — словари замкнутого набора 078; перепись «сколько миров ответило» ведёт слой
запросов ядра, модуль ничего не хранит.

`deliver`: адресат у нас жив → общая функция доставки от имени автора из нагрузки → `{found: true, message}`; нет —
`{found: false}`. `deliver_all`: запрос адресован этому миру (охват `world` по id его комнаты) либо всему дереву —
всем агентам главной комнаты и вложенных локальных комнат, кроме автора; `nested` в нагрузке — затем тот же адресный
запрос мирам своих вложенных удалённых комнат (рассылка вглубь, вердикт 19.10). Битая нагрузка — `ValueError`: ядро
отдаст инициатору ошибку ответа с текстом."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.channels import RequestError
from kernel.entities.identifiers import Identifier, IdentifierError
from modules.basic_tools import state
from modules.basic_tools.common import ACTIVITY_KINDS, find, kind_of
from modules.basic_tools.tools.broadcast import (DELIVER_ALL_KIND, recipients_of_room, remote_rooms_of,
                                                 request_nested_worlds)
from modules.basic_tools.tools.deliver import build_message
from modules.basic_tools.tools.parent import FIND_PARENT_KIND, parent_across_rooms

NOT_FOUND = {'found': False}


def _payload(request, kind):
    payload = request.payload
    if not isinstance(payload, dict):
        raise ValueError(f'нагрузка запроса {kind} — словарь, получено {type(payload).__name__}')
    return payload


def _identifier(payload, name, kind):
    value = payload.get(name)
    try:
        return Identifier.parse(value, expected=ACTIVITY_KINDS)
    except IdentifierError as error:
        raise ValueError(f'поле «{name}» запроса {kind} не разобрано: {error}') from None


def _content(payload, kind):
    text = payload.get('text') or ''
    chunks = tuple(payload.get('chunks') or ())
    if not isinstance(text, str):
        raise ValueError(f'поле «text» запроса {kind} — строка')
    if not text and not chunks:
        raise ValueError(f'запрос {kind} без текста и чанков')
    return text, chunks


def _hidden(payload, kind):
    """Флаг `inference.hide_from` отправителя из нагрузки (ТЗ контракта вызова §3.2); нагрузка мира старой версии без
    поля — не скрывать."""
    hidden = payload.get('hidden', False)
    if not isinstance(hidden, bool):
        raise ValueError(f'поле «hidden» запроса {kind} — булево')
    return hidden


async def on_deliver_request(request):
    kind = 'basic_tools.deliver'
    payload = _payload(request, kind)
    target_id = _identifier(payload, 'target', kind)
    author = _identifier(payload, 'author', kind)
    text, chunks = _content(payload, kind)
    variants = payload.get('variants', [])
    if not isinstance(variants, (list, tuple)) or not all(isinstance(item, str) for item in variants):
        raise ValueError(f'поле «variants» запроса {kind} — список строк')
    target = find(target_id)
    if target is None:
        return NOT_FOUND
    try:
        message_id = state.CTX.kernel_add_message_atomic(target.id, build_message(author, text, chunks, tuple(variants),
                                                                                  hidden=_hidden(payload, kind)))
    except ActivityNotFoundError:
        return NOT_FOUND
    return {'found': True, 'message': message_id.value}


async def on_deliver_all_request(request):
    kind = DELIVER_ALL_KIND
    payload = _payload(request, kind)
    author = _identifier(payload, 'author', kind)
    text, chunks = _content(payload, kind)
    nested = payload.get('nested', False)
    if not isinstance(nested, bool):
        raise ValueError(f'поле «nested» запроса {kind} — булево')
    main_room = state.CTX.kernel_get_main_room_atomic()
    answer = {'main_room': main_room.value if main_room is not None else None, 'delivered': (), 'worlds': ''}
    if main_room is None:
        return answer
    recipients = recipients_of_room(main_room, exclude=author, descend=True)
    delivered = ()
    if recipients:
        hidden = _hidden(payload, kind)
        pairs = tuple((recipient.id, build_message(author, text, chunks, hidden=hidden)) for recipient in recipients)
        try:
            ids = state.CTX.kernel_add_multi_messages_atomic(pairs)
        except ActivityNotFoundError:
            ids = ()
        delivered = tuple(f'{recipient.id.value}:{message_id.value}' for recipient, message_id in zip(recipients, ids))
    answer['delivered'] = delivered
    rooms = remote_rooms_of(main_room) if nested else ()
    if rooms:
        answer['worlds'] = await request_nested_worlds(payload, request.deadline, rooms)
    return answer


async def on_find_parent_request(request):
    """`find_parent`: зеркало комнаты ребёнка у нас (комната с эмиттером) → ближайший живой предок по флагам по её
    родословной (эмиттер комнаты и выше, сквозь комнаты этого мира) → `{found, parent, kind}`; у нас подходящего нет —
    тот же запрос выше, от нашей верхней комнаты. Комнаты нет или она без эмиттера (это сам ребёнок, а не зеркало) —
    `{found: false}`. Только находит: писать найденному — `send_message_interroom`."""
    kind = FIND_PARENT_KIND
    payload = _payload(request, kind)
    room = find(_identifier(payload, 'room', kind))
    if room is None or room.emitter_id is None:
        return NOT_FOUND
    flags = {name: payload.get(name) for name in ('agents', 'tools')}
    if not all(isinstance(value, bool) for value in flags.values()):
        raise ValueError(f'поля «agents» и «tools» запроса {kind} — булевы')
    parent, top = parent_across_rooms(room.lineage, room.room_id, **flags)
    if parent is not None:
        return {'found': True, 'parent': parent.id.value, 'kind': kind_of(parent)}
    try:
        outcome = await state.CTX.kernel_request_module_async(kind, dict(payload, room=top.value),
                                                              scope='tree',
                                                              deadline=state.SETTINGS.interroom.reply_timeout_sec)
    except RequestError:
        return NOT_FOUND                    # каналов нет: выше нашего мира никого
    for reply in outcome.replies.values():
        if isinstance(reply, dict) and reply.get('found'):
            return reply
    return NOT_FOUND
