# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть прежним путём — файлом в папке просмотрщика; gui его больше не принимает (тест стенда)."""


async def render(chunk_id, op, args, api):
    return 'text/plain', b'old'
