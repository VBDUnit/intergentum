# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kernel.events import FORM_SYNC, HandlerResult
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, Processor
from kernel.multimodal.errors import EffectorExecutionError, EffectorRegistrationError
from kernel.workers import MODE_IN_PROCESS
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase
from tests.contract.kernel.worker_pool import samples as wsamples
import wm_probe_bodies as bodies

TEXT = ('text/plain',)


class WP01(WorkerAsyncCase):
    async def test_bad_timeout_leaks_worker(self):
        kernel = self.make_worker_kernel()
        with as_module('owner'):
            from kernel.workers import RemoteWorkerPool
            pool = RemoteWorkerPool(kernel, name='leak', mode=MODE_IN_PROCESS, max_workers=1)
        with self.assertRaises(ValueError):
            await pool.run_async(wsamples.add, (1, 2), timeout=-1)
        print('\nWP-01: workers', pool.worker_count(), 'idle', pool.idle_count(), pool.debug_snapshot())
        try:
            await asyncio.wait_for(pool.run_async(wsamples.add, (1, 2)), 1.0)
            print('WP-01: next task ran')
        except asyncio.TimeoutError:
            print('WP-01: next task HANGS (worker lost)')
        try:
            await asyncio.wait_for(pool.close_async(timeout=0.3), 2.0)
            print('WP-01: close ok')
        except asyncio.TimeoutError:
            print('WP-01: close_async HANGS')


class MM(MultimodalAsyncCase):
    def k(self):
        return self.make_kernel(multimodal_pool_mode='in_process')

    def pooled(self, kernel, name, session, **kw):
        return self.register(kernel, Processor(name=name, session=session, types=TEXT, execution=EXECUTION_POOL_ONLY, **kw))

    async def test_mm03_fused_vs_unfused(self):
        kernel = self.k()
        self.pooled(kernel, 'processor_text_frames', bodies.Frames, output_stream=True)
        self.pooled(kernel, 'processor_text_empty', bodies.Empty)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_empty'))
        fused = [c.text async for c in chain.iterate_async(self.text('2'))]
        print('\nMM-03 fused:', fused)
        try:
            unfused = [c.text async for c in chain.iterate_async(self.text('2'), fuse=False)]
            print('MM-03 unfused:', unfused)
        except Exception as e:
            print('MM-03 unfused raised:', type(e).__name__, e)

    async def test_mm04_session_after_pool_closed(self):
        kernel = self.k()
        eff = self.pooled(kernel, 'processor_text_same', bodies.Same)
        await kernel.multimodal.shutdown_pool_async()
        try:
            async with eff.session_async(self.text('x')) as s:
                pass
        except BaseException as e:
            print('\nMM-04 raised:', type(e).__name__, e, '| context:', type(e.__context__).__name__)
        print('MM-04 running after:', eff._state.get())

    async def test_mm01_enter_vs_atomic_delete(self):
        kernel = self.k()
        eff = self.register(kernel, Processor(name='processor_text_same', session=bodies.Same, types=TEXT))
        state = eff._state
        real = state.compare_exchange
        fired = []

        class Cell:
            def get(self):
                return state.get()

            def compare_exchange(self, expected, new):
                if not fired:
                    fired.append(True)
                    with as_module('demo'):
                        kernel.multimodal.kernel_delete_effector_atomic('processor_text_same')
                    print('\nMM-01: deleted under lock; exists =', kernel.multimodal.kernel_effector_exists_atomic('processor_text_same'))
                return real(expected, new)

            def add(self, d):
                return state.add(d)
        eff._state = Cell()
        try:
            r = await eff.invoke_async(self.text('abc'))
            print('MM-01: invoke after delete SUCCEEDED ->', r.text)
        except Exception as e:
            print('MM-01: invoke rejected', type(e).__name__, e)

    async def test_mm02_stale_route_cache(self):
        kernel = self.k()
        conv = lambda name, pairs, cost: Converter(name=name, session=bodies.Same, pairs=pairs, routable=True, lossy=False, cost=cost)
        self.register(kernel, conv('converter_a_b', {'test/a': 'test/b'}, 10))
        self.register(kernel, conv('converter_b_c', {'test/b': 'test/c'}, 10))
        router = kernel.multimodal.router
        real = router._search
        def search(*a):
            names = real(*a)
            self.register(kernel, conv('converter_a_c', {'test/a': 'test/c'}, 1))
            return names
        router._search = search
        first = kernel.multimodal.kernel_find_route_non_atomic('test/a', 'test/c')
        router._search = real
        second = kernel.multimodal.kernel_find_route_non_atomic('test/a', 'test/c')
        print('\nMM-02 first', first.names, 'second (after cheap registered)', second.names)

    async def test_mm05_retire_then_async_delete(self):
        kernel = self.k()
        self.register(kernel, Processor(name='processor_text_same', session=bodies.Same, types=TEXT))
        await kernel.multimodal.kernel_retire_effectors_of_async('demo')
        try:
            with as_module('demo'):
                await asyncio.wait_for(kernel.multimodal.kernel_delete_effector_async('processor_text_same'), 2)
            print('\nMM-05 async delete after retire ok')
        except Exception as e:
            print('\nMM-05 async delete after retire:', type(e).__name__, e)

    async def test_mm06_veto_async_delete(self):
        kernel = self.k()
        self.register(kernel, Processor(name='processor_text_same', session=bodies.Same, types=TEXT))
        with as_module('guard'):
            kernel.events.kernel_subscribe_atomic('before_kernel_delete_effector_async', lambda p: HandlerResult.veto('нельзя'), FORM_SYNC)
        with as_module('demo'):
            await asyncio.wait_for(kernel.multimodal.kernel_delete_effector_async('processor_text_same'), 2)
        print('\nMM-06 exists after vetoed async delete:', kernel.multimodal.kernel_effector_exists_atomic('processor_text_same'))
