# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лямбда как тело: нет имени для трассы, нет отдельного теста."""


def init(ctx):
    ctx.kernel_register_act_atomic('fs.file.read', lambda path: None)  # НАРУШЕНИЕ
