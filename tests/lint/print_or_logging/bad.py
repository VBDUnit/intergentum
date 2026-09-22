# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Печать и логгер вместо оповещений ядра."""
import logging  # НАРУШЕНИЕ


def report_non_atomic(ctx, text):
    print(text)  # НАРУШЕНИЕ
    return logging
