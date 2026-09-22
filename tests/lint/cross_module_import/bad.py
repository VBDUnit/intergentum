# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прямой импорт соседа мимо обязательной процедуры вызова."""
from modules.roles.public.api import check_rights  # НАРУШЕНИЕ
import modules.inference  # НАРУШЕНИЕ


def init(ctx):
    return check_rights, modules
