# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Управляемое распознавание для стенда GUI.

Оснастка — не образец: код tests/ не копируется в модули и ядро.
"""
from kernel.multimodal import AsyncSingleShotSession
from sync.async_floor import AsyncManualResetEvent

READS = []
ENTERED = AsyncManualResetEvent(name='probe-content-entered')
RELEASE = AsyncManualResetEvent(name='probe-content-release')
BLOCK = False
DEFAULT_DESCRIPTION = {'version': 1, 'mode': 'stream', 'content_type': 'application/octet-stream',
               'bytes': None, 'decoded_bytes': 1024, 'resources': [], 'operation': 'segment',
               'part_bytes': 128, 'buffer_bytes': 512, 'bytes_per_s': 4194304}
DESCRIPTION = dict(DEFAULT_DESCRIPTION)
SEGMENTS = []


async def gui_probe_content_describe(chunk_id, op, args, api):
    return 'struct', dict(DESCRIPTION)


async def gui_probe_content_render(chunk_id, op, args, api):
    SEGMENTS.append((op, dict(args)))
    if op == 'segment':
        return 'application/octet-stream', await api.read_async(args.get('offset', 0), args.get('size', 128))
    return 'struct', {'error': 'unknown_op'}


class Header(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = bytes(await input.read_async(0, min(input.size, 4096)))
        READS.append(len(head))
        ENTERED.set()
        if BLOCK:
            await RELEASE.wait(lambda: BLOCK)
        return {'value': 'text/x-probe' if head.startswith(b'PRB1') else None, 'extensions': ['prb']}


class NewHeader(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = bytes(await input.read_async(0, min(input.size, 4096)))
        return {'value': 'text/x-new-probe' if head.startswith(b'NEW1') else None, 'extensions': ['new']}
