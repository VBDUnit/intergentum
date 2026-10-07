# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери контекста модуля (вердикт к отчёту 1.13, в.1): постфикс метода и класс двери совпадают при объявлении,
`async def` только у `_async`, цель из-за двери — того же класса, вызов мимо двери — ошибка, класс контекста
проверяется целиком, дверь подставляет идентичность модуля."""
from kernel.action_context import current_identity
from kernel.modules import ModuleContext
from kernel.modules.doors import (ContextDoorError, async_door, atomic_door, check_context_doors, check_target,
                                  current_door, door_class_of, non_atomic_door)
from tests.base import FmaosAsyncTestCase, FmaosTestCase


class _FakeContext:
    module_name = 'fake_mod'

    def __init__(self, alive=True):
        self._alive = alive

    def _check_alive(self):
        if not self._alive:
            raise RuntimeError('dead')


def kernel_probe_atomic():
    return 'atomic'


def kernel_probe_non_atomic():
    return 'non_atomic'


async def kernel_probe_async():
    return 'async'


class DoorDeclarationTest(FmaosTestCase):
    def test_postfix_classes(self):
        self.assertEqual(door_class_of('kernel_x_atomic'), 'atomic')
        self.assertEqual(door_class_of('kernel_x_long_atomic'), 'long_atomic')
        self.assertEqual(door_class_of('kernel_x_non_atomic'), 'non_atomic')
        self.assertEqual(door_class_of('kernel_x_async'), 'async')
        self.assertIsNone(door_class_of('kernel_x'))

    def test_door_refuses_a_foreign_postfix(self):
        with self.assertRaises(ContextDoorError):
            @atomic_door
            def kernel_wrong_non_atomic(self):
                return None
        with self.assertRaises(ContextDoorError):
            @non_atomic_door
            def kernel_wrong_atomic(self):
                return None
        with self.assertRaises(ContextDoorError):
            @atomic_door
            def kernel_no_postfix(self):
                return None

    def test_door_checks_async_def(self):
        with self.assertRaises(ContextDoorError):
            @atomic_door
            async def kernel_coro_atomic(self):
                return None
        with self.assertRaises(ContextDoorError):
            @async_door
            def kernel_plain_async(self):
                return None

    def test_class_check_demands_a_door_on_every_kernel_method(self):
        class Bare:
            def kernel_thing_atomic(self):
                return None
        with self.assertRaises(ContextDoorError) as caught:
            check_context_doors(Bare)
        self.assertIn('kernel_thing_atomic', str(caught.exception))

        class Decorated:
            @atomic_door
            def kernel_thing_atomic(self):
                return None

            def helper(self):
                return None
        self.assertIs(check_context_doors(Decorated), Decorated)
        self.assertIs(check_context_doors(ModuleContext), ModuleContext, 'настоящий контекст проходит проверку')


class DoorRuntimeTest(FmaosAsyncTestCase):
    def test_call_outside_a_door_is_refused(self):
        self.assertIsNone(current_door())
        with self.assertRaises(ContextDoorError) as caught:
            check_target(kernel_probe_atomic)
        self.assertIn('мимо двери', str(caught.exception))

    async def test_target_class_must_match_the_door(self):
        class Ctx(_FakeContext):
            @atomic_door
            def kernel_good_atomic(self):
                return check_target(kernel_probe_atomic)()

            @atomic_door
            def kernel_bad_atomic(self):
                return check_target(kernel_probe_non_atomic)()

            @non_atomic_door
            def kernel_bad_non_atomic(self):
                return check_target(kernel_probe_atomic)()

            @async_door
            async def kernel_bad_async(self):
                return await check_target(kernel_probe_atomic)()

            @async_door
            async def kernel_good_async(self):
                return await check_target(kernel_probe_async)()

        ctx = Ctx()
        self.assertEqual(ctx.kernel_good_atomic(), 'atomic')
        with self.assertRaises(ContextDoorError):
            ctx.kernel_bad_atomic()
        with self.assertRaises(ContextDoorError):
            ctx.kernel_bad_non_atomic()
        self.assertIsNone(current_door(), 'дверь закрыта и после ошибки')

        with self.assertRaises(ContextDoorError):
            await ctx.kernel_bad_async()
        self.assertEqual(await ctx.kernel_good_async(), 'async')
        self.assertIsNone(current_door())

    def test_door_opens_a_frame_with_the_module_identity_and_checks_liveness(self):
        seen = {}

        class Ctx(_FakeContext):
            @atomic_door
            def kernel_who_atomic(self):
                seen['identity'] = current_identity()
                seen['door'] = current_door()
                return None

        Ctx().kernel_who_atomic()
        self.assertEqual(seen, {'identity': 'fake_mod', 'door': 'atomic'})
        with self.assertRaises(RuntimeError):
            Ctx(alive=False).kernel_who_atomic()

    def test_nested_doors_restore_the_outer_class(self):
        class Ctx(_FakeContext):
            @non_atomic_door
            def kernel_outer_non_atomic(self):
                self.kernel_inner_atomic()
                return current_door()

            @atomic_door
            def kernel_inner_atomic(self):
                return current_door()

        self.assertEqual(Ctx().kernel_outer_non_atomic(), 'non_atomic')
