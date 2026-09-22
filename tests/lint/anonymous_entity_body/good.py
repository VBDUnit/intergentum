# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело — именованная функция уровня модуля в своём файле."""
from modules.demo.acts.fs_read import body


def init(ctx):
    ctx.kernel_register_act_atomic('fs.file.read', body)
