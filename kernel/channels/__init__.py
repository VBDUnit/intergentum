# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каналы миров и рассылка (заход 1.14; ТЗ `TZ_phase1_14_process_rooms_and_broadcast.md`, записка
`design_process_rooms.md`).

Ядро — транспорт канала процесса вверх и каналов к дочерним мирам одним классом (`WorldChannel`): поток-читатель,
разбор единиц на сообщения и объекты, приоритетный писатель. Модуль захватывает канал вверх только из `init` и
получает дверь владельца `StdioHandleContext`: сообщения туда и обратно и владельческие объекты на приём; волны
рассылки к нему не попадают и через него не отправляются. Рассылка `kernel_broadcast_atomic` — волна по всему дереву
процессов с дедупом по номеру волны.
"""
from kernel.channels.endpoint import ActEndpoint, ChannelEndpoint, EnvironmentEndpoint
from kernel.channels.broadcast import BROADCAST_DOOR_ACTS, BroadcastReport
from kernel.channels.errors import (BroadcastNoChannelsError, BroadcastPayloadError, ChannelError, ChannelOverflowError,
                                    RequestError, RequestHandlerError, StdioCaptureError, StdioHandleClosedError)
from kernel.channels.kinds import Finish, GlobalsSnapshot, LaunchParams, Wave
from kernel.channels.manager import BROADCAST_ARRIVED, BroadcastArrivedPayload, KernelChannelManager
from kernel.channels.node import PROTOCOL_NATIVE, PROTOCOL_TEXT, PROTOCOLS, WorldChannel
from kernel.channels.uplink import EnvironmentIO, StdioHandleContext, UplinkSpec

__all__ = [
    'ActEndpoint', 'ChannelEndpoint', 'BROADCAST_DOOR_ACTS', 'BroadcastReport', 'BroadcastNoChannelsError',
    'BroadcastPayloadError', 'ChannelError', 'ChannelOverflowError', 'RequestError', 'RequestHandlerError',
    'StdioCaptureError', 'StdioHandleClosedError', 'Finish', 'GlobalsSnapshot', 'LaunchParams', 'Wave',
    'BROADCAST_ARRIVED', 'BroadcastArrivedPayload', 'KernelChannelManager', 'PROTOCOL_NATIVE', 'PROTOCOL_TEXT',
    'PROTOCOLS', 'WorldChannel', 'StdioHandleContext', 'UplinkSpec', 'EnvironmentIO', 'EnvironmentEndpoint',
]
