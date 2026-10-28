# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть пробного просмотрщика: страница — байтами, сведения — структурой, `boom` — поломка, `slow` — долго,
`file` — чтение файла машины ручками `api` (окно, сведения, папка)."""
import asyncio

CALLS = []


async def render(chunk_id, op, args, api):
    CALLS.append((chunk_id, op))
    if op == 'boom':
        raise RuntimeError('probe viewer broke')
    if op == 'slow':
        await asyncio.sleep(5)
    if op == 'file':
        path = args['path']
        return 'struct', {'info': await api.file_info_async(path),
                          'window': await api.read_file_async(path, 2, 3) if args.get('exists', True) else None,
                          'whole': await api.read_file_async(path) if args.get('exists', True) else None,
                          'listing': await api.list_dir_async(args['dir']) if 'dir' in args else None}
    if op == 'info':
        return 'struct', {'size': api.size, 'head': await api.read_async(0, 4), 'language': args.get('language')}
    return 'image/png', b'page-' + str(args.get('page', 0)).encode()
