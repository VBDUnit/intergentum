# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записка `design_bootstrap_and_run.md` §2.4–§2.5: двери модуля к жизни процесса.

Проекция ленты на канал процесса строится дверью контекста над захваченным каналом (не прямым импортом объекта ядра):
только у владельца канала, одна на канал, при выгрузке модуля писатель выписывает хвост и выходит. Удержание «не
завершай Run» модуля записывается в журнал регистраций: не закрытое к выгрузке снимает ядро с предупреждением."""
import asyncio

from kernel.channels import StdioCaptureError
from kernel.channels.projection import FeedProjection, OutboxPolicy, OVERFLOW_REFUSE_NEW, ProjectionReports
from kernel.entities.activity import AgentActivityParams
from tests.contract.kernel.process_rooms._support import (DEADLINE, PROTOCOL_NATIVE, ChannelsAsyncContractCase, Peer,
                                                          as_module, module_state, set_dir, text, wait_until_async)
from tests._support.waiting import SILENCE

POLICY = OutboxPolicy(19, OVERFLOW_REFUSE_NEW)


def _reports():
    return ProjectionReports(overflow=lambda limit, evicted: None, not_sent=lambda message, error: None)


class FeedProjectionDoorTest(ChannelsAsyncContractCase):
    def _load(self, kernel):
        return kernel.modules.kernel_load_modules_non_atomic(set_dir('capture'), {})

    async def test_owner_gets_a_projection_over_its_handle_others_do_not(self):
        kernel, peer = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        self._load(kernel)
        owner = module_state('cap_a').CTX
        projection = owner.kernel_create_feed_projection_atomic(POLICY, _reports())
        self.assertIsInstance(projection, FeedProjection)
        self.assertIs(projection.channel, module_state('cap_a').HANDLE, 'проекция — над ручкой владельца')
        with self.assertRaises(StdioCaptureError):
            module_state('cap_b').CTX.kernel_create_feed_projection_atomic(POLICY, _reports())
        with self.assertRaises(StdioCaptureError, msg='одна проекция на канал: писатель в канал — один'):
            owner.kernel_create_feed_projection_atomic(POLICY, _reports())
        projection.offer(text('наружу'))
        writer = asyncio.ensure_future(projection.writer_async())
        self.assertIsNotNone(await peer.next_unit_async(Peer.is_message), 'писатель проекции пишет в канал')
        await asyncio.wait_for(kernel.modules.unload_all_async(), DEADLINE)
        await asyncio.wait_for(writer, DEADLINE)               # выгрузка: финиш проекции — писатель вышел
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    async def test_without_uplink_there_is_no_projection(self):
        kernel, _ = self.make_channels_kernel()
        self._load(kernel)
        with self.assertRaises(StdioCaptureError):
            module_state('cap_a').CTX.kernel_create_feed_projection_atomic(POLICY, _reports())
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)


class RunHoldDoorTest(ChannelsAsyncContractCase):
    def _load(self, kernel):
        return kernel.modules.kernel_load_modules_non_atomic(set_dir('capture'), {})

    def _main_room(self, kernel):
        with as_module('starter'):
            return kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())

    async def test_a_hold_left_open_is_released_at_unload_with_a_warning(self):
        kernel, _ = self.make_channels_kernel()
        self._load(kernel)
        main = self._main_room(kernel)
        hold = module_state('cap_a').CTX.kernel_hold_run_atomic('модуль держит Run')
        self.assertEqual(kernel.activities.kernel_run_holds_of_atomic('cap_a'), (hold.hold_id,))
        kernel.activities.kernel_delete_room_long_atomic(main)
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE), 'удержание держит Run')
        await asyncio.wait_for(kernel.modules.unload_all_async(), DEADLINE)
        self.assertEqual(kernel.activities.kernel_run_holds_of_atomic('cap_a'), ())
        self.assertTrue(any('run_holds' in str(note.payload) for note in self.notifications(
            kernel, 'modules.registration_auto_removed')), 'незакрытое удержание снято ядром — громко')
        self.assertTrue(await wait_until_async(lambda: not kernel.is_alive()), 'последнее удержание снято — Run кончился')

    async def test_a_hold_released_by_the_module_leaves_no_warning(self):
        kernel, _ = self.make_channels_kernel()
        self._load(kernel)
        ctx = module_state('cap_a').CTX
        with ctx.kernel_hold_run_atomic('коротко'):
            pass
        hold = ctx.kernel_hold_run_atomic('дверью')
        self.assertTrue(ctx.kernel_release_run_hold_atomic(hold.hold_id))
        self.assertFalse(ctx.kernel_release_run_hold_atomic(hold.hold_id), 'второй раз — нечего закрывать')
        await asyncio.wait_for(kernel.modules.unload_all_async(), DEADLINE)
        self.assertFalse(any('run_holds' in str(note.payload) for note in self.notifications(
            kernel, 'modules.registration_auto_removed')))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
