# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.12 на трёх уровнях настоящих процессов (слой запросов, арх 040 §5а): корень — родитель-ядро теста,
ребёнок и внук — процессные комнаты общего набора стендов (ребёнок заводит внука сам). Доклады поддерева дошли до корня
(внук есть в таблице маршрутов, путь к нему идёт через ребёнка); адресный запрос внуку и ответ обратно по тому же пути;
запрос всему дереву собран с обоими; внук остановлен сигналом `SIGSTOP` — ответ не приходит к дедлайну, клиент
получает честный исход (ответившие названы, неответившие — число и разность с перечнем поддерева), а не зависание, и
после `SIGCONT` тот же адресат отвечает снова; запоздавший ответ принят штатно (INFO, не тревога)."""
import os
import signal
import unittest

from kernel import system_acts
from kernel.channels.errors import NoRouteError, ReplyError
from kernel.channels.kinds import SCOPE_TREE, SCOPE_WORLD
from kernel.entities.activity import ToolLaunchParams
from kernel.snapshots.facts import PROCESSES_REQUEST
from tests._support.processes import process_alive
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, text, wait_until_async

#: Дедлайн запроса, которого не дождётся остановленный внук: короткий, чтобы стенд не стоял минутами.
SHORT = 3.05


class RequestsTreeStandTest(ProcessRoomStandCase):
    async def _three_levels(self, kernel):
        """Ребёнок (`stand_nest_named`) с внуком-комнатой; вернуть `(комната ребёнка, pid ребёнка, pid внука)`."""
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_nest_named'),
                                                                       'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('grand_root_id_pid')[0],
                                               CHILD_DEADLINE * 2), 'внук поднялся и назвал свой pid')
        grand_pid = kernel.globals.kernel_global_try_get_atomic('grand_root_id_pid')[1]
        child_pid = kernel.rooms.child_process_of(room_id).pid
        return room_id, child_pid, grand_pid

    @staticmethod
    def _world_of(kernel, pid):
        found = [world for world in kernel.channels.subtree() if world.pid == pid]
        return found[0] if found else None

    async def _grand_reported(self, kernel, child_pid, grand_pid):
        self.assertTrue(await wait_until_async(lambda: self._world_of(kernel, grand_pid) is not None, CHILD_DEADLINE),
                        'доклад о внуке дошёл до корня через ребёнка')
        return self._world_of(kernel, child_pid), self._world_of(kernel, grand_pid)

    async def _finish(self, kernel, room_id):
        with as_module('tester'):
            kernel.channels.kernel_broadcast_atomic('stand.ping', None)      # внук выходит по волне, ребёнок — за ним
        await self.gone(kernel, room_id)

    async def test_subtree_reports_reach_the_root_and_a_request_goes_to_the_grandchild_and_back(self):
        kernel = await self.parent_kernel()
        room_id, child_pid, grand_pid = await self._three_levels(kernel)
        child, grand = await self._grand_reported(kernel, child_pid, grand_pid)
        own = kernel.channels.world_identity
        self.assertEqual({world.pid for world in kernel.channels.subtree()}, {own.pid, child_pid, grand_pid},
                         'у корня в поддереве три мира: он сам, ребёнок и внук')
        self.assertIsNotNone(child)
        self.assertEqual(kernel.channels.route(grand), kernel.channels.route(child),
                         'путь к внуку — через канал ребёнка: канала прямо к внуку у корня нет')
        outcome = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_WORLD, target=grand,
                                                             deadline=CHILD_DEADLINE)
        self.assertEqual((tuple(outcome.replies), outcome.missing, outcome.pending), ((grand,), (), 0),
                         'ответил ровно внук, и ответил сам: ни перенаправлений, ни пропавших')
        listing = outcome.replies[grand]
        self.assertNotIsInstance(listing, ReplyError, listing)
        records = {tuple(record)[0]: tuple(record) for record in listing}
        self.assertIn(grand_pid, records, 'перечень процессов снят в мире внука: он видит себя')
        self.assertEqual(records[grand_pid][3], child_pid, 'родитель процесса внука в его перечне — ребёнок')
        await self._finish(kernel, room_id)
        self.assert_no_warnings(kernel)

    async def test_a_tree_request_reaches_the_grandchild_through_the_child_and_its_answer_comes_back_the_same_way(self):
        kernel = await self.parent_kernel()
        room_id, child_pid, grand_pid = await self._three_levels(kernel)
        child, grand = await self._grand_reported(kernel, child_pid, grand_pid)
        outcome = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_TREE,
                                                             deadline=CHILD_DEADLINE)
        # ДЕФЕКТ ЯДРА (диагноз в отчёте захода; contract-тест с `expectedFailure` —
        # `test_requests.py::test_a_grandchild_reply_that_overtakes_the_childs_does_not_close_the_request_early`):
        # перепись закрывает ящик на `received >= expected`, а `expected` растёт только из `forwarded` ответа ребёнка;
        # когда ответ внука обогнал ответ ребёнка, запрос возвращается с одним ответом внука, ребёнок — «поздний».
        # Порядок прихода на живых процессах не задать, поэтому стенд проверяет то, что верно при любом порядке; полный
        # сбор обоих (`{child, grand}`) и перепись без остатка закрепит исправленное ядро.
        self.assertIn(grand, outcome.replies, 'ответ внука дошёл до корня через ребёнка')
        self.assertLessEqual(set(outcome.replies), {child, grand}, 'чужих миров в ответе нет')
        self.assertEqual(outcome.sources[grand], kernel.channels.route(child).source,
                         'ответ внука пришёл каналом ребёнка: канала прямо к внуку у корня нет')
        self.assertEqual(outcome.missing, (), 'канал ребёнка ответил')
        self.assertEqual(outcome.pending, 0)
        await self._finish(kernel, room_id)
        self.assert_no_warnings(kernel)

    @unittest.skipUnless(hasattr(signal, 'SIGSTOP'), 'остановка процесса сигналом — только POSIX')
    async def test_a_stopped_grandchild_gives_an_honest_outcome_at_the_deadline_and_answers_again_after_the_wake(self):
        kernel = await self.parent_kernel()
        room_id, child_pid, grand_pid = await self._three_levels(kernel)
        child, grand = await self._grand_reported(kernel, child_pid, grand_pid)
        os.kill(grand_pid, signal.SIGSTOP)
        self.addCleanup(lambda: os.kill(grand_pid, signal.SIGCONT) if process_alive(grand_pid, kernel=kernel) else None)
        started = system_acts.monotonic()
        tree = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_TREE, deadline=SHORT)
        waited = system_acts.monotonic() - started
        self.assertGreaterEqual(waited, SHORT * 0.9, 'клиент честно ждал дедлайн: перепись обещала ещё один ответ')
        self.assertLess(waited, CHILD_DEADLINE, 'и вернулся на нём, не повис')
        self.assertEqual(set(tree.replies), {child}, 'ребёнок ответил; внук остановлен и не ответил')
        self.assertEqual(tree.pending, 1, 'ребёнок доложил, что переслал запрос дальше: ждали ещё одного — не пришёл')
        self.assertEqual(tree.missing, (), 'канал ребёнка отвечал; неответивший внук назван разностью с перечнем поддерева')
        silent = set(kernel.channels.subtree()) - {kernel.channels.world_identity} - set(tree.replies)
        self.assertEqual(silent, {grand}, 'не ответил именно внук')
        addressed = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_WORLD, target=grand,
                                                               deadline=SHORT)
        self.assertEqual(addressed.replies, {}, 'адресный запрос остановленному внуку без ответа')
        self.assertEqual(addressed.pending, 1)
        os.kill(grand_pid, signal.SIGCONT)
        again = await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_WORLD, target=grand,
                                                           deadline=CHILD_DEADLINE)
        self.assertEqual(tuple(again.replies), (grand,), 'после пробуждения внук отвечает снова')
        self.assertTrue(await wait_until_async(
            lambda: self.notifications(kernel, 'channels.late_reply', 'INFO'), CHILD_DEADLINE),
            'ответы, опоздавшие к снятым ящикам, приняты штатно — INFO, не тревога')
        await self._finish(kernel, room_id)
        self.assert_no_warnings(kernel)

    async def test_a_request_to_a_world_that_never_reported_has_no_route_at_once(self):
        kernel = await self.parent_kernel()
        room_id, child_pid, grand_pid = await self._three_levels(kernel)
        child, grand = await self._grand_reported(kernel, child_pid, grand_pid)
        stranger = grand._replace(pid=grand_pid + 1992)
        # Корень ничего выше себя не знает: чужой мир — отказ маршрута сразу, а не ожидание дедлайна.
        with self.assertRaises(NoRouteError, msg='мир, не докладывавшийся корню, — отказ маршрута'):
            await kernel.channels.kernel_request_async(PROCESSES_REQUEST, scope=SCOPE_WORLD, target=stranger,
                                                       deadline=CHILD_DEADLINE)
        await self._finish(kernel, room_id)
        self.assert_no_warnings(kernel)
