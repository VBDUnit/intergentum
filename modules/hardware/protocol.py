# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки штатного нативного транспорта для клиента и сборщика."""
from kernel.serialization.structural import RECIPIENT_PROCESS_WITHOUT_KERNEL, DetachedUnpackContext, PackModes
from kernel.transport.native_protocol import NativeTransportProtocol

READY = ('ready', 2)
FRAME_LIMIT = 1024 * 1024
READ_CHUNK = 65536


def native_protocol():
    return NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL),
                                   unpack_context=DetachedUnpackContext(), max_unit_bytes=FRAME_LIMIT)
