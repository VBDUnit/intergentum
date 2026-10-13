# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import asyncio
import unittest
from sync.async_pool import AsyncObjectPool


class WP05(unittest.IsolatedAsyncioTestCase):
    async def test_idle_over_cap(self):
        made = []
        async def factory():
            made.append(object()); return made[-1]
        pool = AsyncObjectPool(factory, max_total=1, max_idle=0, name='p', quantum=0.05)
        obj = await pool.acquire_async(lambda: True)
        waiter = asyncio.ensure_future(pool.acquire_async(lambda: True))
        await asyncio.sleep(0.01)
        pool.release(obj)
        waiter.cancel()
        try:
            await waiter
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.2)
        print('\nWP-05 idle', pool.idle_count(), 'max_idle 0')
        await pool.close_async(lambda: True)
