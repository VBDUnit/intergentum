# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.16, п.18, §2.2: аренда воркера пула — объекты и задачи на одном воркере, очистка и возврат или
списание по остаткам, потолок аренд, простой аренды, лимит по ключу."""
import asyncio

from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization.structural import BODY_FILE_REF, RECIPIENT_PROCESS_WITHOUT_KERNEL, PackModes
from kernel.workers import (LEFTOVER_DISCARD, LEFTOVER_WARN, MODE_IN_PROCESS, WORKER_STOPPED, RemoteLeaseExpiredError)
from tests._support import world, worker_gates
from tests._support.waiting import wait_until_async
from tests.contract.kernel.worker_pool import objects
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, as_module, within


def _warnings(kernel, code):
    return [n for n in kernel.notifications.ring_snapshot() if n.code == code and n.severity == SEVERITY_WARNING]


class LeaseTest(WorkerAsyncCase):
    async def test_file_of_a_chunk_given_to_a_leased_object_lives_until_the_lease_ends(self):
        """Чанк уехал в арендованный воркер ссылкой на файл тела при создании объекта, а читается следующей задачей.
        Скоуп тела, открытый укладкой, живёт до конца аренды, а не до ответа на задачу создания: между ними такт
        свопа мог нагреть блок (файл стал двойником) и удалить двойник по бюджету — объект читал бы пустоту."""
        kernel = self.make_worker_kernel(block_swap_twin_budget=0)
        pool = self.pool(kernel, max_workers=1, max_free=1,
                         pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                                              foreign_file_body=BODY_FILE_REF, file_ref_threshold=0))
        chunk = await self.cold_chunk(kernel, seed=21)
        path = chunk.body_location_atomic().path
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.ChunkKeeper, (chunk,)))
            self.assertEqual(self.swap_state(kernel).held, 1, 'скоуп живёт после ответа на задачу создания')
            self.assertTrue((await chunk.request_warm_async()).changed)
            await self.cycle(kernel)                                # бюджет двойников — ноль: без скоупа файл бы удалили
            self.assertTrue(world.exists(path), 'файл тела под скоупом аренды живёт')
            report = await within(lease.call_async(ref, 'read'))
            self.assertTrue(report['by_reference'])
            self.assertEqual(report['head'], bytes(await chunk.read_async(0, 16)))
            await within(lease.release_async(ref))
        self.assertEqual(self.swap_state(kernel).held, 0, 'конец аренды закрыл скоупы')
        await self.cycle(kernel)
        self.assertFalse(world.exists(path), 'после аренды двойник сверх бюджета убран')
        self.assertEqual(_warnings(kernel, 'blocks.hold_leaked'), [])

    async def test_objects_and_tasks_share_one_worker(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=2)
        async with pool.lease_async() as lease:
            first = await within(lease.create_async(objects.Counter, (1,)))
            second = await within(lease.create_async(objects.Counter, (2,)))
            await within(lease.call_async(first, 'add', (10,)))
            await within(lease.set_async(second, 'value', 5))
            self.assertEqual(await within(lease.get_async(first, 'value')), 11)
            self.assertEqual(await within(lease.run_async(objects.sum_counters, (first, second))), 16)
            pid_a = await within(lease.call_async(first, 'pid'))
            pid_b = await within(lease.call_async(second, 'pid'))
            self.assertEqual(pid_a, pid_b, 'все объекты аренды — на одном воркере')
            await within(lease.release_async(first))
            await within(lease.release_async(second))
        self.assertEqual(pool.idle_count(), 1, 'чистая аренда — воркер возвращён')
        self.assertEqual(_warnings(kernel, 'workers.lease_leftovers'), [])

    async def test_leftovers_discard_worker_by_default_with_warning(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter))
            pid = await within(lease.call_async(ref, 'pid'))
        self.assertEqual(len(_warnings(kernel, 'workers.lease_leftovers')), 1)
        self.assertNotEqual(await within(pool.run_async(_pid_of_new_counter)), pid,
                            'по умолчанию воркер с остатками списан')

    async def test_leftovers_with_warn_policy_return_worker(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, leftover_policy=LEFTOVER_WARN)
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter))
            pid = await within(lease.call_async(ref, 'pid'))
        self.assertEqual(len(_warnings(kernel, 'workers.lease_leftovers')), 1)
        self.assertEqual(await within(pool.run_async(_pid_of_new_counter)), pid, 'политика «предупредить» — воркер цел')

    async def test_leaked_object_discards_worker_under_any_policy(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, leftover_policy=LEFTOVER_WARN)
        async with pool.lease_async() as lease:
            leaky = await within(lease.create_async(objects.Leaky))
            pid = await within(lease.run_async(_pid_of_new_counter))
            del leaky
        self.assertNotEqual(await within(pool.run_async(_pid_of_new_counter)), pid,
                            'объект пережил очистку — воркер списан всегда')

    async def test_settings_give_pool_defaults(self):
        kernel = self.make_worker_kernel(workers_leftover_objects=LEFTOVER_WARN, workers_max_leases_per_worker=7,
                                         workers_lease_idle_timeout=12.5)
        pool = self.pool(kernel)
        self.assertEqual((pool.leftover_policy, pool.max_leases, pool.lease_idle_timeout), (LEFTOVER_WARN, 7, 12.5))

    async def test_default_policy_discards(self):
        self.assertEqual(self.pool(self.make_worker_kernel()).leftover_policy, LEFTOVER_DISCARD)

    async def test_max_leases_recreates_worker(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, max_leases=2)
        pids = []
        for _ in range(3):
            async with pool.lease_async() as lease:
                pids.append(await within(lease.run_async(_pid_of_new_counter)))
        self.assertEqual(pids[0], pids[1])
        self.assertNotEqual(pids[1], pids[2], 'после потолка аренд воркер пересоздан')

    async def test_idle_lease_expires(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, lease_idle_timeout=0.3)
        stopped = []
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(WORKER_STOPPED, stopped.append, FORM_SYNC)
        pid = await within(pool.run_async(_pid_of_new_counter))        # единственный воркер пула: его же и арендуем
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter))
            self.assertTrue(await wait_until_async(lambda: lease.expired), 'простаивающая аренда истекла по таймеру')
            # Сторож ставит «истекла» до убийства воркера: выход из аренды раньше конца убийства дал бы вторую
            # остановку того же воркера. Тест ждёт событие «остановлен» — убийство закончено, порядок не от времени.
            self.assertTrue(await wait_until_async(lambda: len(stopped) == 1), 'воркер истёкшей аренды убит')
            with self.assertRaises(RemoteLeaseExpiredError):
                await within(lease.call_async(ref, 'add'))
        self.assertEqual(len(_warnings(kernel, 'workers.lease_expired')), 1)
        self.assertNotEqual(await within(pool.run_async(_pid_of_new_counter)), pid, 'истёкшая аренда — воркер убит')

    async def test_call_that_outlives_the_lease_deadline_kills_the_worker(self):
        """ТЗ 1.15ж, пакет 6.4 (вердикт 4.7): аренда с дедлайном живёт до него — вызов, который не укладывается, пул
        обрывает убийством воркера (механизм таймаута задачи); ошибка — «дедлайн аренды», воркер списан."""
        from kernel import system_acts
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        async with pool.lease_async(deadline=system_acts.monotonic() + 0.905) as lease:
            ref = await within(lease.create_async(objects.Counter, (5,)))
            pid = await within(lease.call_async(ref, 'pid'))
            with self.assertRaises(RemoteLeaseExpiredError) as caught:
                await within(lease.call_async(ref, 'slow', (19.92,)))
            self.assertIn('дедлайн аренды', str(caught.exception))
            self.assertTrue(lease.expired)
        self.assertNotEqual(await within(pool.run_async(_pid_of_new_counter)), pid, 'воркер за дедлайном — убит')

    async def test_lease_past_its_deadline_refuses_calls_and_is_discarded(self):
        from kernel import system_acts
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        async with pool.lease_async() as lease:
            pid = await within(lease.run_async(_pid_of_new_counter))
        async with pool.lease_async(deadline=system_acts.monotonic() - 1) as lease:
            with self.assertRaises(RemoteLeaseExpiredError):
                await within(lease.run_async(_pid_of_new_counter))
        self.assertNotEqual(await within(pool.run_async(_pid_of_new_counter)), pid, 'аренда за дедлайном — воркер списан')

    async def test_long_call_is_not_idleness(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, lease_idle_timeout=0.3)
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter, (4,)))
            self.assertEqual(await within(lease.call_async(ref, 'slow', (1.0,))), 4, 'идущий вызов — не простой')
            await within(lease.release_async(ref))
        self.assertEqual(_warnings(kernel, 'workers.lease_expired'), [])

    async def test_calls_of_one_lease_are_serialized(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter))
            values = await within(asyncio.gather(*(lease.call_async(ref, 'add') for _ in range(20))))
            self.assertEqual(sorted(values), list(range(1, 21)), 'вызовы встали в очередь, ни один не потерян')
            await within(lease.release_async(ref))

    async def test_lease_in_process_mode(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, mode=MODE_IN_PROCESS, max_workers=1, max_free=1)
        async with pool.lease_async() as lease:
            ref = await within(lease.create_async(objects.Counter, (3,)))
            self.assertEqual(await within(lease.call_async(ref, 'add', (2,))), 5)
            await within(lease.release_async(ref))


class KeyLimitTest(WorkerAsyncCase):
    async def test_one_key_is_serialized_other_keys_are_independent(self):
        """Ворота вместо окон по времени: каждая задача отмечает «вошёл» и держится, пока тест не откроет ей ворота.
        «Другой ключ шёл одновременно» — обе метки «вошёл» стоят при закрытых воротах (ни один не вышел); «один ключ
        последовательно» — в журнале порядка вход второго задачи ключа `a` строго после выхода первой."""
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=3, max_free=3, max_per_key=1)
        folder = self.tmp_dir()
        runs = {tag: asyncio.ensure_future(pool.run_async(worker_gates.hold, (folder, tag, tag), key=key))
                for tag, key in (('a1', 'a'), ('a2', 'a'), ('b', 'b'))}
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'b'))
        self.assertTrue(await wait_until_async(lambda: worker_gates.is_marked(folder, 'a1.in')
                                               or worker_gates.is_marked(folder, 'a2.in')), 'кто-то из ключа a вошёл')
        entered = [tag for tag in ('a1', 'a2') if worker_gates.is_marked(folder, f'{tag}.in')]
        self.assertEqual(len(entered), 1, 'второй задаче ключа a места нет, пока первая держит ворота')
        self.assertFalse(worker_gates.is_marked(folder, f'{entered[0]}.out'))
        self.assertFalse(worker_gates.is_marked(folder, 'b.out'), 'ключ b вошёл, пока a держит: шли одновременно')
        first = entered[0]
        second = 'a2' if first == 'a1' else 'a1'
        worker_gates.open_gate(folder, 'b')
        worker_gates.open_gate(folder, first)
        worker_gates.open_gate(folder, second)
        self.assertEqual(sorted(await within(asyncio.gather(*runs.values()))), ['a1', 'a2', 'b'])
        order = [line for line in worker_gates.journal(folder) if line.startswith(('a1', 'a2'))]
        self.assertEqual(order, [f'{first}:in', f'{first}:out', f'{second}:in', f'{second}:out'],
                         'задачи одного ключа не перекрываются')
        self.assertEqual(pool.key_count(), 0, 'учёт ключей не растёт')

    async def test_key_limit_applies_to_leases(self):
        """Первая аренда держится на воротах: вторая обязана ждать ключ, пока ворота закрыты, — окно задано сигналом
        теста, а не длительностью работы."""
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=2, max_per_key=1)
        folder = self.tmp_dir()
        order = []

        async def leased(tag):
            async with pool.lease_async(key='k') as lease:
                order.append(('in', tag))
                await within(lease.run_async(worker_gates.hold, (folder, tag, tag)))
                order.append(('out', tag))

        runs = [asyncio.ensure_future(leased(tag)) for tag in ('first', 'second')]
        self.assertTrue(await wait_until_async(lambda: worker_gates.is_marked(folder, 'first.in')
                                               or worker_gates.is_marked(folder, 'second.in')), 'кто-то из аренд вошёл')
        entered = [tag for tag in ('first', 'second') if worker_gates.is_marked(folder, f'{tag}.in')]
        self.assertEqual(len(entered), 1, 'вторая аренда ключа ждёт, пока первая держит ворота')
        self.assertEqual(order, [('in', entered[0])])
        for tag in ('first', 'second'):
            worker_gates.open_gate(folder, tag)
        await within(asyncio.gather(*runs))
        self.assertEqual([kind for kind, _ in order], ['in', 'out', 'in', 'out'])
        self.assertEqual(pool.key_count(), 0)


    async def test_cancelled_waiter_does_not_leak_key(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=2, max_per_key=1)
        folder = self.tmp_dir()
        busy = asyncio.ensure_future(pool.run_async(worker_gates.hold, (folder, 'busy'), key='k'))
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'busy'), 'ключ k занят работающей задачей')
        waiter = asyncio.ensure_future(pool.run_async(worker_gates.hold, (folder, 'waiter'), key='k'))
        for _ in range(3):
            await asyncio.sleep(0)                  # даём ждущему встать в очередь по ключу; отмена верна в любой точке
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        worker_gates.open_gate(folder, 'busy')
        await within(busy)
        self.assertFalse(worker_gates.is_marked(folder, 'waiter.in'), 'ждущий по ключу в тело не входил')
        self.assertEqual(pool.key_count(), 0)


def _pid_of_new_counter():
    return objects.Counter().pid()
