# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""base64 внутри системы: байты и так живут байтами, кодировать их в текст незачем."""
import base64  # НАРУШЕНИЕ


def pack_chunk_non_atomic(body):
    return base64.b64encode(body)
