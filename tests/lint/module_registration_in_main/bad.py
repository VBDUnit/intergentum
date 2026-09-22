# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрация из подпапки: init перестаёт быть оглавлением модуля."""
from modules.demo.tools.read_file import DESCRIPTOR, body


def register(ctx):
    ctx.kernel_register_tool_atomic(DESCRIPTOR, body)  # НАРУШЕНИЕ
