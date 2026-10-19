# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик волн `broadcast_arrived_atomic` (арх §16, ТЗ 2.6 §2.4) — асинхронная задача под кадром модуля: свои три
вида нагрузки, остальное — не наше. `deliver` — адресат у нас жив → доставка от имени автора из нагрузки → волна
подтверждения; `deliver_all` — всем агентам своего мира → подтверждение с числом; `ack` — побудка ждуна по GUID.
Транзит волн — ядро (дедупликация по номеру волны), модуль дальше ничего не пускает. Битая нагрузка — WARNING и
выброс, не падение."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.identifiers import Identifier, IdentifierError
from modules.basic_tools import state
from modules.basic_tools.lib.common import ACTIVITY_KINDS, find
from modules.basic_tools.tools import waves
from modules.basic_tools.tools.broadcast import recipients_of_room
from modules.basic_tools.tools.deliver import build_message

BOOTSTRAP_MODULE = 'bootstrap'
ROOT_ROOM_FUNCTION = 'get_root_room'


class _Malformed(ValueError):
    pass


def _field(payload, name, kind):
    if not isinstance(payload, dict) or name not in payload or not isinstance(payload[name], kind):
        raise _Malformed(f'в нагрузке нет поля «{name}» нужного вида')
    return payload[name]


def _author(payload):
    value = payload.get('author') if isinstance(payload, dict) else None
    if value is None:
        return None
    try:
        return Identifier.parse(value, expected=ACTIVITY_KINDS)
    except IdentifierError as error:
        raise _Malformed(f'автор нагрузки не разобран: {error}') from None


def _content(payload):
    text = _field(payload, 'text', str)
    chunks = tuple(_field(payload, 'chunks', (tuple, list)))
    if not text and not chunks:
        raise _Malformed('нагрузка без текста и чанков')
    return text, chunks


def _malformed(kind, error):
    state.CTX.kernel_notify_atomic(waves.SEVERITY_WARNING, 'basic_tools.wave_malformed',
                                   f'битая нагрузка волны «{kind}» выброшена: {error}')


def _deliver(payload):
    guid = _field(payload, 'guid', bytes)
    try:
        target_id = Identifier.parse(_field(payload, 'target', str), expected=ACTIVITY_KINDS)
    except IdentifierError as error:
        raise _Malformed(f'адресат нагрузки не разобран: {error}') from None
    author = _author(payload)
    text, chunks = _content(payload)
    target = find(target_id)
    if target is None:
        return None
    try:
        message_id = state.CTX.kernel_add_message_atomic(target.id, build_message(author, text, chunks))
    except ActivityNotFoundError:
        return None
    state.CTX.kernel_broadcast_atomic(waves.KIND_ACK, waves.ack_payload(guid, (f'{target.id.value}:{message_id.value}',)))
    return None


def _root_room():
    """Главная комната этого мира — публичной функцией бутстрапа по обязательной процедуре; нет — `None`."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(BOOTSTRAP_MODULE):
        return None
    names = {info.name for info in ctx.kernel_get_module_public_functions_atomic(BOOTSTRAP_MODULE)}
    if ROOT_ROOM_FUNCTION not in names:
        return None
    return ctx.kernel_call_module_function_atomic(BOOTSTRAP_MODULE, ROOT_ROOM_FUNCTION)


def _deliver_all(payload):
    guid = _field(payload, 'guid', bytes)
    author = _author(payload)
    text, chunks = _content(payload)
    root_room = _root_room()
    if root_room is None:
        return None
    recipients = recipients_of_room(root_room, exclude=author, descend=True)
    if not recipients:
        state.CTX.kernel_broadcast_atomic(waves.KIND_ACK, waves.ack_payload(guid, ()))
        return None
    pairs = tuple((recipient.id, build_message(author, text, chunks)) for recipient in recipients)
    try:
        ids = state.CTX.kernel_add_multi_messages_atomic(pairs)
    except ActivityNotFoundError:
        return None
    delivered = tuple(f'{recipient.id.value}:{message_id.value}' for recipient, message_id in zip(recipients, ids))
    state.CTX.kernel_broadcast_atomic(waves.KIND_ACK, waves.ack_payload(guid, delivered))
    return None


def _ack(payload):
    guid = _field(payload, 'guid', bytes)
    world = _field(payload, 'world', str)
    delivered = tuple(_field(payload, 'delivered', (tuple, list)))
    found, box = state.ACKS.try_get(guid)
    if found:
        box.add(world, delivered)
    return None


HANDLERS = {waves.KIND_DELIVER: _deliver, waves.KIND_DELIVER_ALL: _deliver_all, waves.KIND_ACK: _ack}


async def on_wave(payload):
    handler = HANDLERS.get(payload.kind)
    if handler is None:
        return None
    try:
        return handler(payload.payload)
    except _Malformed as error:
        _malformed(payload.kind, error)
        return None
