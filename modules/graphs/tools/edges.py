# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы связей — `graph_add_edge[_interroom]`, `graph_remove_edge[_interroom]` (арх §7; ТЗ graphs §2).

Связи как сущности нет: «A пишет B» — право A на тул отправки с адресатом B (Grant-API ролей, режим значения) плюс
строка в проекции «Каналы связи:» у агента-отправителя. Без `_interroom` — обе активности в комнате вызвавшего, тул
отправки `send_message`; с `_interroom` — любые комнаты, `send_message_interroom`. Четыре тула — одно тело (`_link`,
`_unlink`) с параметром «межкомнатный ли». Концы — любые живые агенты и тулы: кого с кем можно соединять, решают права
вызвавшего на эти тулы, а не тело. Агентам-концам — разовые записки о новой и снятой связи (`notes.py`; решение
владельца 03.11, прежде их писал gui): у двусторонней разговор начинает `from_activity_id`.

Снапшот-контракт — РЕСТАРТ: расширение ролей идемпотентно (значение уже проходит — правок нет), строка проекции
заменяется той же; отзыв повторно — честное «снимать нечего»."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.graphs import channels, common, notes, state, texts
from modules.graphs.description import BOTH, DIRECTIONS, FORWARD, _pairs
from modules.graphs.common import argument

SEND = 'send_message'
SEND_INTERROOM = 'send_message_interroom'
RETRACTED = 'retracted'
STILL_ALLOWED = 'still_allowed'
NO_GUARANTEE = 'retracted_no_guarantee'


def _ends(from_activity_id, to_activity_id, direction, default, interroom):
    """Разбор концов и направления → `((первый, второй), пары (отправитель, получатель), тул отправки, None)` либо
    `(…, отказ)`."""
    direction = (direction or default).strip().casefold()
    if direction not in DIRECTIONS:
        return None, None, None, texts.refusal('bad_direction', value=direction)
    found = []
    for text in (from_activity_id, to_activity_id):
        activity_id, refusal = common.parse_id(text)
        if refusal is not None:
            return None, None, None, refusal
        activity, refusal = common.alive(activity_id)
        if refusal is not None:
            return None, None, None, refusal
        found.append(activity)
    first, second = found
    if first.id == second.id:
        return None, None, None, texts.refusal('same')
    tool = SEND_INTERROOM if interroom else SEND
    if not interroom:
        room = common.me().room_id
        for activity in found:
            if activity.room_id != room:
                return None, None, None, texts.refusal('other_room', id=activity.id.value,
                                                       tool='graph_add_edge_interroom')
    if not state.CTX.kernel_tool_exists_atomic(tool):
        return None, None, None, texts.refusal('no_send_tool', tool=tool)
    return (first, second), _pairs(first, second, direction), tool, None


def _projection_line(target, description, tool, interroom):
    if interroom:
        return texts.text('channels_line_interroom', target=target.id.value, tool=tool, description=description)
    return texts.text('channels_line', target=target.id.value, description=description)


async def connect(sender, target, description, tool, interroom=False):
    """Одна связь «sender пишет target»: право (расширение ролей) и строка проекции у агента → `(строка ответа,
    изменилось ли)`. Отказ ролей — `ValueError`, нет ролей — `RolesMissing` (решает вызывающий). Общая для тулов связей
    и `graph_io`."""
    before = common.recognizer_allows(sender.id, tool, {common.TARGET_ARGUMENT: target.id.value}) is True
    await common.roles_extend_async(sender.id, tool, common.TARGET_ARGUMENT, target.id.value,
                                    common.other_arguments(tool))
    projected = channels.is_agent(sender) and channels.put(
        sender, target.id.value, _projection_line(target, description, tool, interroom))
    if before and not projected:
        return texts.text('already', source=sender.id.value, target=target.id.value), False
    return texts.text('linked', source=sender.id.value, target=target.id.value, tool=tool), True


async def _link(from_activity_id, to_activity_id, description, direction, interroom):
    description = (description or '').strip()
    if not description:
        return texts.refusal('empty_description')
    limit = state.SETTINGS.limits.max_description_chars
    if len(description) > limit:
        return texts.refusal('long_description', limit=limit)
    ends, pairs, tool, refusal = _ends(from_activity_id, to_activity_id, direction, FORWARD, interroom)
    if refusal is not None:
        return refusal
    before = notes.ways(*ends, tool)
    lines, changed = [], False
    for sender, target in pairs:
        try:
            line, done = await connect(sender, target, description, tool, interroom)
        except common.RolesMissing:
            return texts.refusal('no_roles')
        except ValueError as error:                   # GrantError ролей: запрет по цепочке, дерево не годится
            return texts.refusal('grant_refused', source=sender.id.value, target=target.id.value, reason=error)
        changed = changed or done
        lines.append(line)
    notes.linked(*ends, tool, before, notes.ways(*ends, tool))
    return _answer(lines, noop=not changed)


def _unlink(from_activity_id, to_activity_id, direction, interroom):
    ends, pairs, tool, refusal = _ends(from_activity_id, to_activity_id, direction, BOTH, interroom)
    if refusal is not None:
        return refusal
    before = notes.ways(*ends, tool)
    lines, changed = [], False
    for sender, target in pairs:
        try:
            outcome = common.roles_retract(sender.id, tool, common.TARGET_ARGUMENT, target.id.value)
        except common.RolesMissing:
            return texts.refusal('no_roles')
        if channels.is_agent(sender):
            changed = channels.drop(sender, target.id.value) or changed
        names = dict(source=sender.id.value, target=target.id.value)
        if outcome.status == RETRACTED:
            changed = True
            lines.append(texts.text('unlinked', **names))
        elif outcome.status == STILL_ALLOWED:
            changed = True
            lines.append(texts.text('still_allowed', **names))
        elif outcome.status == NO_GUARANTEE:
            changed = True
            lines.append(texts.text('no_guarantee', **names))
        else:
            lines.append(texts.text('nothing_to_remove', reason=outcome.reason, **names))
    notes.unlinked(*ends, before, notes.ways(*ends, tool))
    return _answer(lines, noop=not changed)


def _answer(lines, *, noop):
    """Ответ тула последним сообщением; ничего не изменилось (право было, проекция та же) — метка «уже было»
    (`tool_noop`, навык gui §2.8)."""
    message = Message((TextChunk('\n'.join(lines)),))
    if noop:
        message.meta.set(AREA_GLOBAL, common.NOOP_KEY, True)
    state.CTX.kernel_add_message_atomic(common.me().id, message)
    return None


async def graph_add_edge(from_activity_id, to_activity_id, description, direction=None):
    return await _link(from_activity_id, to_activity_id, description, direction, False)


async def graph_add_edge_interroom(from_activity_id, to_activity_id, description, direction=None):
    return await _link(from_activity_id, to_activity_id, description, direction, True)


async def graph_remove_edge(from_activity_id, to_activity_id, direction=None):
    return _unlink(from_activity_id, to_activity_id, direction, False)


async def graph_remove_edge_interroom(from_activity_id, to_activity_id, direction=None):
    return _unlink(from_activity_id, to_activity_id, direction, True)


FROM = argument('from_activity_id', 'id живой активности — первый конец связи',
                'id of a live activity — the first end of the link')
TO = argument('to_activity_id', 'id живой активности — второй конец связи', 'id of a live activity — the second end')
DESCRIPTION_ARGUMENT = argument('description', 'когда и что писать по этой связи — увидит агент-отправитель',
                                'when and what to write over this link — the sending agent will see it')
ADD_DIRECTION = argument('direction', 'forward (по умолчанию) — первый пишет второму; backward — второй первому; both '
                                      '— оба', 'forward (default) — the first writes to the second; backward — the '
                                               'second to the first; both — both', optional=True)
REMOVE_DIRECTION = argument('direction', 'какое направление снять: forward, backward или both (по умолчанию — связь '
                                         'целиком)', 'which direction to remove: forward, backward or both (default — '
                                                     'the whole link)', optional=True, default=BOTH)
META = (('only_direct_resolution', True),)
COMMON = dict(group='graphs', external=False, meta=META, required=False, default_timeout=60)

ADD = dict(
    name='graph_add_edge',
    description={'ru': 'Связать две живые активности своей комнаты: дать одной право писать другой (send_message). '
                       'Агенту-отправителю в ленту ляжет строка «Каналы связи» с описанием — когда и что писать; '
                       'агентам-концам — записка о связи (у двусторонней разговор начинает первый конец).',
                 'en': 'Link two live activities of your room: give one the right to write to the other '
                       '(send_message). The sending agent gets a «Communication channels» line with the description — '
                       'when and what to write; the agents at the ends get a note about the link (in a two-way link the first end starts '
                       'the conversation).'},
    arguments=(FROM, TO, DESCRIPTION_ARGUMENT, ADD_DIRECTION), **COMMON)
ADD_INTERROOM = dict(
    name='graph_add_edge_interroom',
    description={'ru': 'Связать две живые активности любых комнат: дать одной право писать другой '
                       '(send_message_interroom). Агенту-отправителю в ленту ляжет строка «Каналы связи» с описанием.',
                 'en': 'Link two live activities of any rooms: give one the right to write to the other '
                       '(send_message_interroom). The sending agent gets a «Communication channels» line with the '
                       'description.'},
    arguments=(FROM, TO, DESCRIPTION_ARGUMENT, ADD_DIRECTION), **COMMON)
REMOVE = dict(
    name='graph_remove_edge',
    description={'ru': 'Снять связь двух активностей своей комнаты: отозвать право писать (send_message) и строку '
                       '«Каналы связи».',
                 'en': 'Remove the link of two activities of your room: revoke the right to write (send_message) and '
                       'the «Communication channels» line.'},
    arguments=(FROM, TO, REMOVE_DIRECTION), **COMMON)
REMOVE_INTERROOM = dict(
    name='graph_remove_edge_interroom',
    description={'ru': 'Снять связь двух активностей любых комнат: отозвать право писать (send_message_interroom) и '
                       'строку «Каналы связи».',
                 'en': 'Remove the link of two activities of any rooms: revoke the right to write '
                       '(send_message_interroom) and the «Communication channels» line.'},
    arguments=(FROM, TO, REMOVE_DIRECTION), **COMMON)

TOOLS = ((ADD, graph_add_edge), (ADD_INTERROOM, graph_add_edge_interroom), (REMOVE, graph_remove_edge),
         (REMOVE_INTERROOM, graph_remove_edge_interroom))
