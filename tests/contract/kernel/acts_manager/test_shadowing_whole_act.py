# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Затенение — как override (концепт 041 «Затенение актов»): оригинал — акт ядра ЦЕЛИКОМ, его обёртка и тело.

Гейты: обёртка оригинала исполняется при вызове оригинала из тела и из обёртки затеняющего; оригинал зовётся 0 или 1
раз на вызов в сумме; пара событий на вызов одна; флаг «внешний мир затронут» оригинала переходит наружу; затеняющий
без обращения к оригиналу обёртку оригинала не исполняет."""
from kernel.acts import (ACT_RUN_AFTER, ACT_RUN_BEFORE, ASYNC_ACT_RUN_AFTER, ASYNC_ACT_RUN_BEFORE, ActProtocolError)
from kernel.events import FORM_SYNC
from tests.contract.kernel.acts_manager._support import (ASYNC, CALLS, KIND_BARE, KIND_WRAPPED, ActsAsyncContractCase,
                                                         ActsContractCase, as_module, async_echo, echo, shadow_double)


def kernel_wrapper(value, *, call_body, raise_external_touched):
    """Обёртка акта ядра (как `_guard` файловых актов): своё дело во внутренней среде, затем тело."""
    CALLS.append('kernel_wrapper')
    return call_body(value) + 1


def kernel_wrapper_skips_body(value, *, call_body, raise_external_touched):
    """Обёртка акта ядра, которая отвечает сама: тело не зовёт, внешний мир не трогает."""
    CALLS.append('kernel_wrapper_skips_body')
    return value


def kernel_wrapper_async(value, *, call_body, raise_external_touched):
    """Обёртка асинхронного акта ядра — синхронная, отдаёт ожидаемое тела (как у файловых двойников)."""
    CALLS.append('kernel_wrapper_async')
    return call_body(value)


def shadow_body_plain(value):
    """Тело затеняющего без оригинала: виртуальная ветка (диск в карантине)."""
    CALLS.append('shadow_body_plain')
    return value * 100


def shadow_body_with_original(value, *, original):
    CALLS.append('shadow_body_with_original')
    return original(value)


def shadow_wrapper_routes(value, *, call_body, raise_external_touched, original):
    """Маршрутизатор модуля: «реальный путь» (чётное) — оригинал целиком; «виртуальный» (нечётное) — своё тело."""
    CALLS.append('shadow_wrapper_routes')
    if value % 2 == 0:
        return original(value)
    return call_body(value)


def shadow_wrapper_original_then_body(value, *, call_body, raise_external_touched, original):
    """Нарушитель: оригинал из обёртки, затем тело, которое зовёт оригинал ещё раз."""
    original(value)
    return call_body(value)


def shadow_wrapper_without_original(value, *, call_body, raise_external_touched):
    CALLS.append('shadow_wrapper_without_original')
    return call_body(value)


async def shadow_body_async_with_original(value, *, original):
    CALLS.append('shadow_body_async_with_original')
    return await original(value)


def shadow_wrapper_async_routes(value, *, call_body, raise_external_touched, original):
    CALLS.append('shadow_wrapper_async_routes')
    return original(value) if value % 2 == 0 else call_body(value)


class WholeOriginalTest(ActsContractCase):
    def kernel_act(self, kernel, wrapper=kernel_wrapper, name='test.thing.read'):
        return self.register(kernel, name, echo, kind=KIND_WRAPPED, wrapper=wrapper)

    def test_original_from_shadow_body_runs_the_kernel_wrapper(self):
        """Корень находки 22.10: прежде оригинал был голым телом ядра — обёртка (защита своп-файлов) пропадала."""
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        self.assertEqual(act.run(20).value, 42)                     # (20 → тело → 20, обёртка +1) × 2
        self.assertEqual(CALLS, ['shadow_double', 'kernel_wrapper', 'echo'])
        self.assert_no_warnings(kernel)

    def test_original_from_shadow_wrapper_and_virtual_branch_without_it(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_body_plain, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_routes)
        outcome = act.run(4)
        self.assertEqual(outcome.value, 5)                          # оригинал целиком: тело 4, обёртка ядра +1
        self.assertTrue(outcome.external_touched, 'тело оригинала тронуло внешний мир — флаг переходит наружу')
        self.assertEqual(CALLS, ['shadow_wrapper_routes', 'kernel_wrapper', 'echo'])
        CALLS.clear()
        self.assertEqual(act.run(3).value, 300)                     # своё тело, оригинал не позван
        self.assertEqual(CALLS, ['shadow_wrapper_routes', 'shadow_body_plain'], 'обёртка ядра без оригинала молчит')

    def test_external_touched_follows_what_the_original_did(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel, wrapper=kernel_wrapper_skips_body)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_body_plain, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_routes)
        outcome = act.run(2)
        self.assertEqual(outcome.value, 2)
        self.assertFalse(outcome.external_touched, 'оригинал ответил обёрткой, тела не звал — мир не тронут')
        self.assertEqual(CALLS, ['shadow_wrapper_routes', 'kernel_wrapper_skips_body'])

    def test_original_at_most_once_across_wrapper_and_body(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_body_with_original, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_original_then_body)
        with self.assertRaises(ActProtocolError):
            act.run(2)

    def test_original_is_fresh_for_every_call(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        self.assertEqual([act.run(1).value, act.run(2).value], [4, 6], 'счётчик «0 или 1» — на вызов, не на акт')

    def test_one_event_pair_per_call_with_the_original_inside(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, lambda payload: seen.append('before'), FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ACT_RUN_AFTER, lambda payload: seen.append('after'), FORM_SYNC)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_body_plain, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_routes)
        act.run(2)
        self.assertEqual(seen, ['before', 'after'], 'вызов оригинала — внутренность акта, не второй акт')

    def test_shadow_wrapper_without_original_parameter_still_works(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_without_original)
        self.assertEqual(act.run(1).value, 4)                       # тело затеняющего зовёт оригинал целиком
        self.assertEqual(CALLS, ['shadow_wrapper_without_original', 'shadow_double', 'kernel_wrapper', 'echo'])

    def test_bare_kernel_original_still_works_from_bare_shadow(self):
        kernel = self.make_acts_kernel()
        act = self.register(kernel, 'test.thing.read', echo, kind=KIND_BARE)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        self.assertEqual(act.run(7).value, 14)
        self.assertEqual(CALLS, ['shadow_double', 'echo'])

    def test_unshadow_restores_the_kernel_wrapper(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_body_plain, kind=KIND_WRAPPED,
                                                 wrapper=shadow_wrapper_routes)
            kernel.acts.kernel_unshadow_act_atomic('test.thing.read')
        self.assertEqual(act.run(3).value, 4)
        self.assertEqual(CALLS, ['kernel_wrapper', 'echo'])


class WholeOriginalAsyncTest(ActsAsyncContractCase):
    def kernel_act(self, kernel):
        return self.register(kernel, 'test.thing.fetch', async_echo, sync=ASYNC, kind=KIND_WRAPPED,
                             wrapper=kernel_wrapper_async)

    async def test_async_original_from_body_and_wrapper(self):
        kernel = self.make_acts_kernel()
        act = self.kernel_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.fetch', shadow_body_async_with_original)
        self.assertEqual((await act.run_async(5)).value, 5)
        self.assertEqual(CALLS, ['shadow_body_async_with_original', 'kernel_wrapper_async', 'async_echo'])
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic('test.thing.fetch')
            kernel.acts.kernel_shadow_act_atomic('test.thing.fetch', shadow_body_async_with_original,
                                                 kind=KIND_WRAPPED, wrapper=shadow_wrapper_async_routes)
        CALLS.clear()
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_BEFORE, lambda payload: seen.append('before'),
                                                  FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_AFTER, lambda payload: seen.append('after'),
                                                  FORM_SYNC)
        outcome = await act.run_async(6)
        self.assertEqual((outcome.value, outcome.external_touched), (6, True))
        self.assertEqual(CALLS, ['shadow_wrapper_async_routes', 'kernel_wrapper_async', 'async_echo'])
        self.assertEqual(seen, ['before', 'after'])
