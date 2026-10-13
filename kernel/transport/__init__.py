# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт между процессами (заход 1.11б; ТЗ `TZ_phase1_11b_transport_protocol.md`, записка `design_transport.md`).

Четыре сущности с жёсткими зонами ответственности: `Transceiver` — отправить и принять сообщение или объект;
`TransportProtocol` — единица обмена ↔ байты (`TextTransportProtocol` для чужих программ и человека,
`NativeTransportProtocol` для своих — поток блоков 078 с записями структурного слоя); `TransportChannel` —
байты ↔ внешний мир (`ActStdioChannel` поверх актов `stdio.*`, `DescriptorChannel` только для процесса без
ядра); `ChildProcess` — дочерний процесс поверх актов `proc.*`. Своего формата байт у транспорта нет.
Пакет пригоден стороне без ядра: модули, кроме `child_process`, ядро не импортируют.
"""
from kernel.transport.act_channel import ActStdioChannel
from kernel.transport.channel import DescriptorChannel, TransportChannel
from kernel.transport.child_process import ChildProcess
from kernel.transport.errors import (CLOSE_CLOSED, CLOSE_EOF, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR, CLOSE_READER_FAILED,
                                     CLOSE_REASONS,
                                     ActsRequiredError, TransportCapabilityError, TransportChannelError,
                                     TransportClosedError, TransportError, TransportProtocolError)
from kernel.transport.native_protocol import NativeTransportProtocol
from kernel.transport.protocol import (KIND_ERROR, KIND_MESSAGE, KIND_OBJECT, UNIT_MESSAGE, UNIT_OBJECT, DecodedUnit,
                                       Diagnostic, TransportCapabilities, TransportDecoder, TransportProtocol)
from kernel.transport.text_protocol import TextTransportProtocol
from kernel.transport.transceiver import Transceiver

__all__ = [
    'Transceiver', 'TransportProtocol', 'TextTransportProtocol', 'NativeTransportProtocol', 'TransportCapabilities',
    'TransportDecoder', 'DecodedUnit', 'Diagnostic', 'TransportChannel', 'ActStdioChannel', 'DescriptorChannel',
    'ChildProcess', 'UNIT_MESSAGE', 'UNIT_OBJECT', 'KIND_MESSAGE', 'KIND_OBJECT', 'KIND_ERROR',
    'CLOSE_EOF', 'CLOSE_PROTOCOL_ERROR', 'CLOSE_CLOSED', 'CLOSE_PEER_DEAD', 'CLOSE_READER_FAILED', 'CLOSE_REASONS',
    'TransportError', 'TransportProtocolError', 'TransportClosedError', 'TransportCapabilityError',
    'TransportChannelError', 'ActsRequiredError',
]
