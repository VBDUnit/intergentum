# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть пробного просмотрщика: страница — байтами, сведения — структурой, `boom` — поломка, `slow` — долго."""
import asyncio

CALLS = []


async def render(chunk_id, op, args, api):
    CALLS.append((chunk_id, op))
    if op == 'boom':
        raise RuntimeError('probe viewer broke')
    if op == 'slow':
        await asyncio.sleep(5)
    if op == 'info':
        return 'struct', {'size': api.size, 'head': await api.read_async(0, 4), 'language': args.get('language')}
    return 'image/png', b'page-' + str(args.get('page', 0)).encode()
