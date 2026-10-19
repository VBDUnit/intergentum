# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Волны межкомнатных отправок (ТЗ 2.6 §2.4): виды нагрузок, сборка нагрузки, ящик подтверждений (GUID → событие и
перечень доставок), потолок нагрузки. Транзит и дедупликацию волн делает ядро; модуль только шлёт и слушает."""
from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.basic_tools import state
from sync.async_floor import AsyncManualResetEvent

KIND_DELIVER = 'basic_tools.deliver'
KIND_DELIVER_ALL = 'basic_tools.deliver_all'
KIND_ACK = 'basic_tools.ack'
KINDS = (KIND_DELIVER, KIND_DELIVER_ALL, KIND_ACK)
GUID_BYTES = 16
MEGABYTE = 1 << 20

__all__ = ('KIND_DELIVER', 'KIND_DELIVER_ALL', 'KIND_ACK', 'KINDS', 'SEVERITY_INFO', 'SEVERITY_WARNING', 'AckBox',
           'open_box', 'close_box', 'deliver_payload', 'deliver_all_payload', 'ack_payload', 'payload_too_big', 'world_name')


class AckBox:
    """Ждун подтверждений одной волны: событие (взводится обработчиком из цикла) и подтверждения `(мир, доставки)`."""

    __slots__ = ('guid', 'event', 'acks')

    def __init__(self, guid):
        self.guid = guid
        self.event = AsyncManualResetEvent(name='basic_tools.ack')
        self.acks = []

    def add(self, world, delivered):
        self.acks.append((world, tuple(delivered)))
        self.event.set()

    async def wait(self, seconds):
        """Ждать первого подтверждения до `seconds` рабочих секунд (секундомер ядра: пауза срок не двигает)."""
        stopwatch = state.CTX.kernel_create_stopwatch_atomic(seconds)
        return await stopwatch.wait_async(self.event)

    async def wait_all(self, seconds):
        """Собирать подтверждения весь срок (рассылка: подтверждений может быть несколько)."""
        stopwatch = state.CTX.kernel_create_stopwatch_atomic(seconds)
        await stopwatch.wait_async()
        return tuple(self.acks)


def open_box():
    guid = state.CTX.kernel_get_act_atomic(act_names.ENTROPY_ACT_NAME).run(GUID_BYTES).value
    box = AckBox(guid)
    state.ACKS.set(guid, box)
    return box


def close_box(box):
    state.ACKS.try_remove(box.guid)


def world_name():
    """Имя своего мира для подтверждений — pid процесса (атомарный акт ядра)."""
    return str(state.CTX.kernel_get_act_atomic(act_names.PID_ACT_NAME).run().value)


def payload_too_big(text, chunks):
    size = len(text or '')
    for chunk in chunks or ():
        size += len(chunk.text) if hasattr(chunk, 'text') else int(getattr(chunk, 'size', 0) or 0)
    return size > state.SETTINGS.wave.max_payload_mb * MEGABYTE


def deliver_payload(guid, target_id, author_id, text, chunks):
    return {'guid': guid, 'target': target_id.value, 'author': author_id.value if author_id is not None else None,
            'text': text or '', 'chunks': tuple(chunks or ())}


def deliver_all_payload(guid, author_id, text, chunks, outside_too):
    return {'guid': guid, 'author': author_id.value if author_id is not None else None, 'text': text or '',
            'chunks': tuple(chunks or ()), 'outside_too': bool(outside_too)}


def ack_payload(guid, delivered):
    return {'guid': guid, 'world': world_name(), 'delivered': tuple(delivered)}
