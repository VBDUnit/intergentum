# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мир слоя примитивов — только через поставщика (вердикт архитектора по вопросу 6 второго ревью): примитив сам
наружу не лезет, а зовёт вызываемые, которые ему дали при создании (`sync.world.World`); единственная реализация
на ОС — `sync/os_world.py`; heartbeat и метки — монотонные часы поставщика (вердикт по вопросу 3). Дочерние процессы
— `spawn`."""
import multiprocessing

from sync.interprocess import InterprocessManualResetEvent, InterprocessMutex
from sync.os_world import os_world
from sync.processes import LinuxProcessInspector, process_inspector
from sync.world import ProcessIdentity, World
from tests._support import world as external
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity


def fake_world(**overrides):
    """Мир из вызываемых ОС с подменой отдельных вопросов — так тест видит, что примитив спрашивает поставщика."""
    real = os_world()
    questions = dict(pid=real.pid, monotonic=real.monotonic, process_alive=real.process_alive,
                     process_start_token=real.process_start_token)
    questions.update(overrides)
    return World(**questions)


def _child_reports_world(mutex, verdict):
    """Тело ребёнка: приехавший примитив несёт мир ОС этого процесса и им же отвечает о себе."""
    world = mutex.world
    verdict.value = int(world is os_world() and world.pid() == external.getpid() and mutex.holder_pid() == 0)


def _dead_child_pid():
    child = multiprocessing.get_context('spawn').Process(target=external.getpid)
    child.start()
    child.join(CHILD_DEADLINE)
    return child.pid


class WorldTest(SyncContractCase):
    def test_world_is_four_callables_and_nothing_else(self):
        with self.assertRaises(TypeError):
            World(pid=1, monotonic=external.monotonic, process_alive=lambda pid: True, process_start_token=lambda pid: 0)
        with self.assertRaises(TypeError):
            World(pid=external.getpid, monotonic=external.monotonic, process_alive=lambda pid: True)
        world = fake_world()
        self.assertEqual(world.pid(), external.getpid())
        self.assertIsInstance(world.monotonic(), float)

    def test_is_same_is_a_proof_of_identity_not_a_guess(self):
        dead = fake_world(process_alive=lambda pid: False)
        self.assertFalse(dead.is_same(external.getpid(), 0), 'мёртвый pid — не тот процесс, каким бы ни был жетон')
        alive = fake_world(process_alive=lambda pid: True, process_start_token=lambda pid: 100)
        self.assertTrue(alive.is_same(external.getpid(), 0), 'жетон не записан — личность держится на одном pid')
        self.assertTrue(alive.is_same(external.getpid(), 100))
        self.assertFalse(alive.is_same(external.getpid(), 101), 'другой жетон старта — переиспользованный pid')
        self.assertFalse(alive.is_same(0, 100))
        unknown = fake_world(process_alive=lambda pid: True, process_start_token=lambda pid: None)
        self.assertTrue(unknown.is_same(external.getpid(), 100), 'ОС жетона не отдала — отбирать замок у живого нельзя')

    def test_identity_and_current_ask_the_world_once_for_the_token(self):
        asked = []

        def start_token(pid):
            asked.append(pid)
            return 4242
        world = fake_world(pid=lambda: 777, process_alive=lambda pid: pid == 777, process_start_token=start_token)
        me = world.current()
        self.assertEqual(me, ProcessIdentity(777, 4242))
        self.assertIs(world.current(), me, 'личность своего процесса не меняется — кешируется')
        self.assertEqual(asked, [777], 'жетон своего процесса спрошен один раз')
        self.assertIsNone(world.identity(778), 'личности у мёртвого нет')
        self.assertEqual(world.identity(777), ProcessIdentity(777, 4242))

    def test_os_world_is_one_per_process_and_speaks_for_the_os(self):
        world = os_world()
        self.assertIs(os_world(), world)
        self.assertIsInstance(world, World)
        self.assertEqual(world.pid(), external.getpid())
        self.assertLessEqual(abs(world.monotonic() - external.monotonic()), 1.0)
        if external.OS_NAME == 'posix' and external.isdir('/proc'):
            self.assertIsInstance(process_inspector(), LinuxProcessInspector)
        me = world.current()
        self.assertEqual(me.pid, external.getpid())
        self.assertTrue(world.is_same(me.pid, me.start_token))
        if me.start_token:
            self.assertFalse(world.is_same(me.pid, me.start_token + 1), 'другой жетон — другой процесс')
        dead = _dead_child_pid()
        self.assertFalse(world.process_alive(dead))
        self.assertIsNone(world.identity(dead))


class PrimitivesAskTheWorldTest(SyncContractCase):
    def test_world_is_required_at_creation(self):
        with self.assertRaises(TypeError):
            InterprocessMutex(name='no-world')
        with self.assertRaises(TypeError):
            InterprocessMutex(name='bad-world', world=object())

    def test_holder_identity_and_heartbeat_come_from_the_world(self):
        world = fake_world(pid=lambda: 424242, monotonic=lambda: 777.5)
        mutex = InterprocessMutex(name='ip-world', world=world)
        mutex.acquire(deadline_sanity(), QUANTUM)
        try:
            snapshot = mutex.debug_snapshot()
            self.assertEqual(snapshot['holder_pid'], 424242, 'pid держателя — ответ поставщика, не os.getpid()')
            self.assertEqual(snapshot['holder_mark'], 777.5, 'heartbeat — часы поставщика')
            self.assertEqual(mutex.holder_pid(), 424242)
        finally:
            mutex.release()
        self.assertEqual(mutex.holder_pid(), 0)
        event = InterprocessManualResetEvent(name='ip-event-world', world=fake_world(pid=lambda: 31337))
        self.assertEqual(event.owner_pid(), 31337)

    def test_liveness_of_a_holder_is_the_worlds_verdict(self):
        nobody = fake_world(process_alive=lambda pid: False)
        mutex = InterprocessMutex(name='ip-nobody', world=nobody)
        mutex.acquire(deadline_sanity(), QUANTUM)
        try:
            self.assertFalse(mutex.holder_alive(), 'поставщик сказал «мёртв» — примитив ОС не переспрашивает')
            self.assertTrue(InterprocessMutex(name='ip-os', world=os_world()).world.process_alive(external.getpid()))
        finally:
            mutex.release()

    def test_primitive_sent_to_another_process_arrives_with_the_os_world(self):
        context = multiprocessing.get_context('spawn')
        mutex = InterprocessMutex(name='ip-travel', world=fake_world(pid=lambda: 1), context=context)
        self.assertIsNot(mutex.world, os_world())
        verdict = context.Value('i', -1)
        child = context.Process(target=_child_reports_world, args=(mutex, verdict), daemon=True)
        child.start()
        child.join(CHILD_DEADLINE)
        self.assertEqual(verdict.value, 1, 'лямбды не едут в другой процесс: там мир — ОС, пока ядро не дало свой')
        self.assertIsNot(mutex.world, os_world(), 'у отправителя мир остался его')


class ProcessListPlausibilityTest(SyncContractCase):
    """ТЗ 1.15ж, пакет 3.4 (старые-20): перечень по жёстким смещениям проверяется на правдоподобие — мусор вместо
    pid и имён даёт ошибку, а не тихий перечень."""

    def test_garbage_records_are_an_error(self):
        from sync.processes import ProcessListError, check_plausible_processes
        good = ((1992, 'launchd', 0, None, None), (905, 'zsh', 1, 1992, None))
        self.assertEqual(check_plausible_processes(good, 'darwin'), good)
        for bad in (((-5, 'x', 0, None, None),), ((7, 'a\x00\x01', 0, None, None),)):
            with self.assertRaises(ProcessListError):
                check_plausible_processes(bad, 'darwin')
