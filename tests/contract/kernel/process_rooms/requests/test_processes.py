# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.10 (§2.10; вердикт §8 В4): перечень процессов сети — запрос `processes.list` по дереву из такта
сборщика фактов; слепок режима `all` несёт процессы ребёнка под именем мира; ребёнок молчит — слепок без него и
WARNING `snapshots.facts_partial`; получатель отвечает своим перечнем."""

from kernel.acts.results import ProcessInfo
from kernel.snapshots import PROCESSES_ALL
from kernel.snapshots import records as frame_records
from kernel.snapshots.facts import PROCESSES_REQUEST, WORLD_NAME_PREFIX
from tests._support import world
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, identity, is_request, reply_to,
                                                                   request, is_reply, wait_until_async)
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase
from tests.contract.kernel.world_lock._support import LOCK_SETTINGS

#: Период сбора фактов в тестах — быстрый; дедлайн запроса дереву — не дольше периода.
PERIOD = 0.1
A = identity(201)
CHILD_PROCESS = (4242, 'child-proc', 1992, 905, '/opt/child')


class ProcessesRequestTest(CascadeAsyncContractCase):
    def _kernel(self, uplink=None):
        kernel, peer = self.make_cascade_kernel(uplink=uplink, snapshot_facts_period=PERIOD, request_deadline=1.5,
                                                **LOCK_SETTINGS)
        return kernel, peer

    async def test_child_processes_land_in_the_all_listing_under_the_world_name(self):
        kernel, _ = self._kernel()
        _a, peer_a = self.world(kernel, 'a')
        context = self.context(kernel, processes=PROCESSES_ALL)
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, PROCESSES_REQUEST))).value
        self.assertEqual(req.scope, 'tree')
        peer_a.send_object(reply_to(req, A, result=[CHILD_PROCESS]))
        world_key = ('/'.join(str(part) for part in A), 4242)
        self.assertTrue(await wait_until_async(lambda: world_key in kernel.snapshots.facts_state().pids(PROCESSES_ALL)))
        frame = context.capture_frame()
        processes = {r.fields[2]: r for r in self.records(frame, frame_records.LABEL_PROCESS)}
        self.assertIn(world.getpid(), processes, 'свои процессы — как раньше')
        self.assertIn(4242, processes)
        record = processes[4242]
        self.assertEqual(record.fields[3], f'{WORLD_NAME_PREFIX}{world_key[0]}/child-proc')
        self.assertEqual((record.fields[4], record.fields[5], record.fields[6]), (1992, 905, '/opt/child'))
        self.assert_no_warnings(kernel)

    async def test_single_miss_is_info_and_a_streak_is_a_warning(self):
        """ТЗ 1.15ж, пакет 6.25 (вердикт 9.2, T-16; арх 090): пропуск мира в одном такте — INFO; WARNING — после
        `snapshot_facts_partial_streak` пропусков подряд одного мира."""
        kernel, _ = self.make_cascade_kernel(snapshot_facts_period=PERIOD, request_deadline=1.5,
                                             snapshot_facts_partial_streak=3, **LOCK_SETTINGS)
        _a, _peer_a = self.world(kernel, 'a')
        self.context(kernel, processes=PROCESSES_ALL)
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'snapshots.facts_partial', 'INFO')))
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'snapshots.facts_partial', 'WARNING')))
        self.assertGreaterEqual(len(self.notifications(kernel, 'snapshots.facts_partial', 'INFO')), 2,
                                'до серии — INFO на каждый пропуск')

    async def test_silent_child_gives_a_partial_listing_with_a_warning(self):
        kernel, _ = self._kernel()
        _a, _peer_a = self.world(kernel, 'a')
        context = self.context(kernel, processes=PROCESSES_ALL)
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'snapshots.facts_partial', 'WARNING')))
        frame = context.capture_frame()
        pids = {r.fields[2] for r in self.records(frame, frame_records.LABEL_PROCESS)}
        self.assertIn(world.getpid(), pids, 'слепок собран без молчавшего')
        text = self.notifications(kernel, 'snapshots.facts_partial', 'WARNING')[0].payload
        self.assertIn('a', text, 'молчавший назван по источнику канала')

    async def test_receiver_answers_with_its_own_listing(self):
        kernel, up = self._kernel(uplink=PROTOCOL_NATIVE)
        req = request(PROCESSES_REQUEST, initiator=identity(1))
        up.send_object(req)
        answer = (await up.next_unit_async(lambda unit: is_reply(unit, req.request_id))).value
        self.assertIsNone(answer.error, answer.error)
        pids = {tuple(item)[0] for item in answer.result}
        self.assertIn(world.getpid(), pids)
        self.assertTrue(all(len(tuple(item)) == len(ProcessInfo._fields) for item in answer.result),
                        'записи ProcessInfo целиком')
