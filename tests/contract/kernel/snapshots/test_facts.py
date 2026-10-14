# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.10 и §2.6: внешние факты собирает фоновая задача актами и кладёт в ячейку — слепок в кадре с
временем сбора не старше периода; процессы: режим «никакие» — записей нет, «все» — свой процесс в I, «дочерние
процессы» — настоящий дочерний процесс появляется в P и исчезает в P; новый акт `sys.process.list` — pid и имя
гарантированы, остальное по запросу и по возможности."""
import asyncio

from kernel.acts import names as act_names
from kernel.acts.model import KIND_ATOMIC
from kernel.acts.results import ProcessInfo
from kernel.snapshots import FACT_CPU_COUNT, FACT_MEMORY, PROCESSES_ALL, PROCESSES_CHILD_PROCESSES, PROCESSES_NONE
from kernel.transport import ChildProcess
from tests._support import world
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, SnapshotsContractCase, as_module, frame_records

#: Период сбора фактов в тестах — быстрый.
PERIOD = 0.05
SLEEPER = (world.PYTHON, '-c', 'import time; time.sleep(60)')


class ProcessListActTest(SnapshotsContractCase):
    def test_process_list_guarantees_pid_and_name_and_includes_us(self):
        kernel = self.make_snapshot_kernel()
        act = kernel.acts.kernel_get_act_atomic(act_names.PROCESS_LIST_ACT_NAME)
        with as_module('tester'):
            listing = act.run().value
            with_parent = act.run(('parent', 'path')).value
        self.assertTrue(listing)
        self.assertTrue(all(isinstance(item, ProcessInfo) for item in listing))
        me = [item for item in listing if item.pid == world.getpid()]
        self.assertEqual(len(me), 1)
        self.assertTrue(me[0].name)
        self.assertIsNone(me[0].parent, 'по умолчанию — pid, имя, старт')
        mine = [item for item in with_parent if item.pid == world.getpid()][0]
        self.assertEqual(mine.parent, world.getppid())
        with self.assertRaises(ValueError):
            with as_module('tester'):
                act.run(('weight',))

    def test_process_list_is_not_an_atomic_act(self):
        """ТЗ 1.15ж, пакет 6.10 (вердикт 7.5; арх 041_builtin): обход процессов машины — ввод-вывод: акт обычный, с
        асинхронным близнецом; из атомарной функции и синхронного обработчика его не зовут."""
        kernel = self.make_snapshot_kernel()
        self.assertNotEqual(kernel.acts.kernel_get_act_atomic(act_names.PROCESS_LIST_ACT_NAME).kind, KIND_ATOMIC)
        twin = kernel.acts.kernel_get_act_atomic(act_names.async_twin(act_names.PROCESS_LIST_ACT_NAME))
        with as_module('tester'):
            listing = asyncio.run(twin.run_async()).value
        self.assertTrue(any(item.pid == world.getpid() for item in listing))


class FactsAndProcessesTest(SnapshotsAsyncContractCase):
    async def test_facts_snapshot_is_in_the_frame_with_its_collection_time(self):
        kernel = self.make_snapshot_kernel(snapshot_facts_period=PERIOD)
        self.room(kernel)
        context = self.context(kernel, facts=(FACT_MEMORY, FACT_CPU_COUNT))
        self.assertTrue(await self.wait_for(lambda: kernel.snapshots.facts_state().collections >= 1))
        frame = context.capture_frame()
        facts = {r.fields[1]: (r.fields[2], r.fields[3]) for r in self.records(frame, frame_records.LABEL_FACT)}
        self.assertEqual(set(facts), {FACT_MEMORY, FACT_CPU_COUNT})
        self.assertEqual(facts[FACT_CPU_COUNT][1], kernel.cpu_count)
        collected_at = facts[FACT_MEMORY][0]
        self.assertIsNotNone(collected_at)
        self.assertLessEqual((frame.time - collected_at).total_seconds(), PERIOD * 20, 'слепок не старше периода с запасом')
        # «P сразу после I вырожден» здесь не проверяется: таймер фактов (PERIOD) может тикнуть между кадрами, и P честно
        # получит новый слепок. Вырожденный P без фактов проверяется там, где таймера нет: `test_frames.py`.
        before = kernel.snapshots.facts_state().collections
        self.assertTrue(await self.wait_for(lambda: kernel.snapshots.facts_state().collections > before))
        delta = context.try_capture_p_frame()
        self.assertEqual({r.fields[1] for r in self.records(delta, frame_records.LABEL_FACT)}, {FACT_MEMORY, FACT_CPU_COUNT},
                         'новый слепок — в P')
        context.release()
        self.assertTrue(await self.wait_for(lambda: not kernel.snapshots.facts_state().running), 'без контекстов сборщик стоит')

    async def test_processes_none_gives_no_records_and_all_lists_ourselves(self):
        kernel = self.make_snapshot_kernel(snapshot_facts_period=PERIOD)
        self.room(kernel)
        quiet = self.context(kernel, processes=PROCESSES_NONE)
        self.assertEqual(self.records(quiet.capture_frame(), frame_records.LABEL_PROCESS), ())
        self.assertFalse(kernel.snapshots.facts_state().running)
        loud = self.context(kernel, processes=PROCESSES_ALL)
        self.assertTrue(await self.wait_for(lambda: kernel.snapshots.facts_state().collections >= 1))
        frame = loud.capture_frame()
        pids = {r.fields[2] for r in self.records(frame, frame_records.LABEL_PROCESS)}
        self.assertIn(world.getpid(), pids)
        self.assertTrue(all(r.fields[1] == PROCESSES_ALL for r in self.records(frame, frame_records.LABEL_PROCESS)))

    async def test_child_process_appears_and_disappears_in_p_frames(self):
        kernel = self.make_snapshot_kernel(snapshot_facts_period=PERIOD)
        self.room(kernel)
        context = self.context(kernel, processes=PROCESSES_CHILD_PROCESSES)
        self.assertTrue(await self.wait_for(lambda: kernel.snapshots.facts_state().collections >= 1))
        context.capture_frame()
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, SLEEPER, cwd=ROOT, name='sleeper')
        try:
            pid = child.pid
            self.assertGreater(pid, 0)
            self.assertTrue(await self.wait_for(lambda: pid in kernel.snapshots.facts_state().pids(PROCESSES_CHILD_PROCESSES)))
            delta = context.try_capture_p_frame()
            appeared = self.records(delta, frame_records.LABEL_PROCESS_APPEARED)
            self.assertEqual([(r.fields[1], r.fields[2]) for r in appeared], [(PROCESSES_CHILD_PROCESSES, pid)])
            self.assertEqual(appeared[0].fields[5], world.getpid(), 'родитель — мы')
        finally:
            with as_module('owner'):
                await child.close_async()
        self.assertTrue(await self.wait_for(lambda: pid not in kernel.snapshots.facts_state().pids(PROCESSES_CHILD_PROCESSES)))
        delta = context.try_capture_p_frame()
        gone = self.records(delta, frame_records.LABEL_PROCESS_DISAPPEARED)
        self.assertEqual([r.fields[2] for r in gone], [pid])
        full = context.capture_i_frame()[1]
        self.assertNotIn(pid, {r.fields[2] for r in self.records(full, frame_records.LABEL_PROCESS)})
