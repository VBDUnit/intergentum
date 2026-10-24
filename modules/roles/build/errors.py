# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отказы сборки набора роли (ТЗ 2.5 §2.6). Текст — по-английски: его читает модель в ответе тула (ТЗ §2.9)."""


class RoleBuildError(ValueError):
    """Роль не собирается; причина — словами."""


class RoleNotFoundError(RoleBuildError):
    """Роли с таким именем или путём нет (или имя неоднозначно)."""
