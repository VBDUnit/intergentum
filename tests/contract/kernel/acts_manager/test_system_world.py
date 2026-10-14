# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь ядра к миру для примитивов слоя (вердикт архитектора по вопросу 6 второго ревью): после старта менеджера
актов ядро создаёт межпроцессные примитивы с миром, каждый вопрос которого — акт (`sys.pid`, `sys.time.monotonic`,
`sys.process.alive`, `sys.process.start_token`); до старта актов мира у ядра нет."""
import multiprocessing

from kernel import system_acts
from kernel.acts import ACT_RUN_BEFORE, KIND_ATOMIC, PUBLIC
from kernel.acts import names as act_names
from kernel.events import FORM_SYNC
from sync.os_world import os_world
from sync.world import World
from tests._support import world as external
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.acts_manager._support import ActsContractCase


def _dead_child_pid():
    child = multiprocessing.get_context('spawn').Process(target=external.getpid)
    child.start()
    child.join(CHILD_DEADLINE)
    return child.pid


class SystemWorldTest(ActsContractCase):
    def test_process_acts_are_atomic_public_and_answer_about_processes(self):
        kernel = self.make_acts_kernel()
        alive = kernel.acts.kernel_get_act_atomic(act_names.PROCESS_ALIVE_ACT_NAME)
        token = kernel.acts.kernel_get_act_atomic(act_names.PROCESS_START_TOKEN_ACT_NAME)
        for act in (alive, token):
            self.assertEqual((act.kind, act.visibility, act.is_kernel_act), (KIND_ATOMIC, PUBLIC, True), act.name)
        self.assertEqual((alive.name, token.name), ('sys.process.alive', 'sys.process.start_token'))
        self.assertTrue(alive.run(external.getpid()).value)
        self.assertFalse(alive.run(_dead_child_pid()).value)
        self.assertEqual(token.run(external.getpid()).value, os_world().process_start_token(external.getpid()))
        self.assertIsNone(token.run(0).value)

    def test_kernel_world_asks_every_question_by_an_act(self):
        self.assertFalse(system_acts.is_bound())
        with self.assertRaises(system_acts.KernelActsNotReadyError):
            system_acts.world()
        kernel = self.make_acts_kernel()
        world = system_acts.world()
        self.assertIsInstance(world, World)
        self.assertIs(system_acts.world(), world, 'один мир ядра на одну привязку актов')
        self.assertIsNot(world, os_world())
        asked = []
        kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, lambda payload: asked.append(payload.act), FORM_SYNC)
        self.assertEqual(world.pid(), external.getpid())
        self.assertIsInstance(world.monotonic(), float)
        self.assertTrue(world.process_alive(external.getpid()))
        self.assertEqual(world.process_start_token(external.getpid()), os_world().process_start_token(external.getpid()))
        self.assertEqual(asked, [act_names.PID_ACT_NAME, act_names.CLOCK_ACT_NAME, act_names.PROCESS_ALIVE_ACT_NAME,
                                 act_names.PROCESS_START_TOKEN_ACT_NAME],
                         'каждый вопрос мира — ровно один акт')
        me = world.current()
        self.assertTrue(world.is_same(me.pid, me.start_token))
        self.assertFalse(world.is_same(_dead_child_pid(), 0))
        kernel.shutdown()
        with self.assertRaises(system_acts.KernelActsNotReadyError):
            system_acts.world()
