# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал на дескрипторах открывает файл сам."""
import io
import os


def _write_all(fd, data):
    with open('/tmp/spill', 'wb') as spill:  # НАРУШЕНИЕ
        spill.write(data)
    with io.open('/tmp/spill2', 'wb') as spill:  # НАРУШЕНИЕ
        spill.write(data)
    return os.write(fd, data)
