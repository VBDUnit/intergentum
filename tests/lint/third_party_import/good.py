# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа своя или её нет."""
from modules.images.lib.microimg import decode_png


def decode_non_atomic(data):
    return decode_png(data)
