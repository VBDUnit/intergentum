# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона: белый список З-10 и `ActionContext` (арх 040 §2/§2.1; навык `kernel-lock` §4–§5; ТЗ §3 п.6–7)."""
import asyncio
import threading

from kernel.action_context import ActionFrame, action_context_snapshot, frame_scope
from kernel.entities.identifiers import RoomId, ToolActivityId
from kernel.lock import (GATED_KINDS, KernelGateError, KernelLock, assert_allowed_here, atomic_operation,
                         in_sync_handler, sync_handler_scope)
from kernel.notifications import KernelNotifications
from kernel.subsystem import KernelSubsystem
from sync.threads import spawn_thread
from tests.contract.kernel.kernel_lock_and_context._support import KernelAsyncContractCase, KernelContractCase
from tests.contract.sync._support import QUANTUM, deadline_sanity


class Ops(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'ops')

    @atomic_operation('ops.gated')
    def gated_atomic(self, kind):
        assert_allowed_here(kind)
        return 'passed'

    @atomic_operation('ops.context')
    def context_atomic(self):
        return self._kernel.kernel_get_action_context_atomic()


SUBSYSTEMS = (('lock', KernelLock), ('acts', __import__('kernel.acts.manager', fromlist=['KernelExternalActsManager']).KernelExternalActsManager), ('notifications', KernelNotifications), ('ops', Ops))
TOOL_ID = ToolActivityId('tool_bell_0112300497_6br_earnest_bell')
ROOM_ID = RoomId('room_bell_0112300497_6br_earnest_bell')
FORBIDDEN = ('act', 'wait', 'render', 'iterative_search', 'long_atomic', 'async', 'task_wait')


class GateTest(KernelContractCase):
    def test_every_forbidden_kind_is_refused_under_atomic_operation(self):
        """Под `in_atomic_operation` каждая запрещённая категория → диагностируемая ошибка с именем операции."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        self.assertEqual(set(FORBIDDEN) | {'atomic_act'}, set(GATED_KINDS))
        for kind in FORBIDDEN:
            with self.subTest(kind=kind):
                with self.assertRaises(KernelGateError) as caught:
                    ops.gated_atomic(kind)
                self.assertIn('ops.gated', str(caught.exception))
                self.assertIn(kind, str(caught.exception))
        self.assertFalse(kernel.lock.is_held_by_current_context(), 'ошибка гейта не оставляет замка')

    def test_atomic_act_passes_and_outside_flags_everything_passes(self):
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        self.assertEqual(kernel.subsystem('ops').gated_atomic('atomic_act'), 'passed')
        for kind in GATED_KINDS:
            assert_allowed_here(kind)          # вне флагов — всё проходит

    def test_every_forbidden_kind_is_refused_under_sync_handler_with_handler_name(self):
        """Под `in_sync_handler` — та же ошибка, текст называет и операцию, и обработчик."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        with kernel.lock.held('ops.emit', deadline_sanity(), QUANTUM):
            with sync_handler_scope('security.on_message'):
                self.assertTrue(in_sync_handler())
                for kind in FORBIDDEN:
                    with self.subTest(kind=kind):
                        with self.assertRaises(KernelGateError) as caught:
                            assert_allowed_here(kind)
                        self.assertIn('security.on_message', str(caught.exception))
                        self.assertIn('ops.emit', str(caught.exception))
                assert_allowed_here('atomic_act')
            self.assertFalse(in_sync_handler())

    def test_unknown_kind_is_a_diagnosable_error(self):
        with self.assertRaises(ValueError):
            assert_allowed_here('teleport')


class ActionContextTest(KernelContractCase):
    def test_push_pop_are_paired_even_on_exception(self):
        frame = ActionFrame(kind='tool_body', module='files', activity=TOOL_ID, room=None, entity='read_file')
        self.assertEqual(action_context_snapshot(), ())
        with self.assertRaises(KeyError):
            with frame_scope(frame):
                self.assertEqual(action_context_snapshot(), (frame,))
                raise KeyError('inside foreign code')
        self.assertEqual(action_context_snapshot(), ())

    def test_frames_are_frozen_and_stack_nests(self):
        outer = ActionFrame(kind='module_function', module='roles', activity=None, room=None, entity='init')
        inner = ActionFrame(kind='act', module='roles', activity=None, room=None, entity='fs.file.read')
        with frame_scope(outer):
            with frame_scope(inner):
                self.assertEqual(action_context_snapshot(), (outer, inner))
            self.assertEqual(action_context_snapshot(), (outer,))
        with self.assertRaises(AttributeError):
            outer.module = 'x'

    def test_atomic_operation_pushes_its_own_frame_and_kernel_reads_a_snapshot(self):
        """Атомарная операция — кадр вида `atomic_operation`; `kernel_get_action_context_atomic` — снимок-кортеж."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        frame = ActionFrame(kind='tool_body', module='files', activity=TOOL_ID, room=ROOM_ID, entity='read_file')
        with frame_scope(frame):
            snapshot = kernel.subsystem('ops').context_atomic()
        self.assertIsInstance(snapshot, tuple)
        self.assertEqual(snapshot[0], frame)
        self.assertEqual(snapshot[-1].kind, 'atomic_operation')
        self.assertEqual(snapshot[-1].entity, 'ops.context')
        with frame_scope(frame):
            with_self = kernel.kernel_get_action_context_atomic(include_self=True)
        self.assertEqual(with_self[-1].entity, 'kernel.get_action_context', 'по флагу — с кадром чтения')
        self.assertEqual(kernel.kernel_get_action_context_atomic(), ())
        self.assertEqual(action_context_snapshot(), ())

    def test_layer_thread_sees_the_stack_and_a_bare_thread_does_not(self):
        """Поток через `sync.spawn_thread` видит стек; голый поток — пуст (правило само здесь под тестом)."""
        frame = ActionFrame(kind='effector', module='images', activity=None, room=None, entity='decoder_png')
        with frame_scope(frame):
            handle = spawn_thread(action_context_snapshot, sanity=deadline_sanity(), name='ctx-thread')
            self.assertEqual(handle.result(deadline_sanity(), QUANTUM), (frame,))
            seen = []
            bare = threading.Thread(target=lambda: seen.append(action_context_snapshot()), name='bare')
            bare.start()
            bare.join(5.0)
            self.assertEqual(seen, [()])


class ActionContextAsyncTest(KernelAsyncContractCase):
    async def test_task_sees_a_copy_taken_at_creation(self):
        """Задача видит копию контекста на момент создания; позднейшие изменения не протекают."""
        frame = ActionFrame(kind='handler', module='hints', activity=None, room=None, entity='on_message')

        async def peek():
            return action_context_snapshot()

        with frame_scope(frame):
            task = asyncio.ensure_future(peek())
        self.assertEqual(await task, (frame,))
        self.assertEqual(action_context_snapshot(), ())
