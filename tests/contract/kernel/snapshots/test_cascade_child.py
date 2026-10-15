# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 «1.15д» п.1–3, 6 (сторона ребёнка; записка §9.2): команда «создать» рождает зеркальный контекст (владелец
— ядро) идемпотентно; «снять» с «какой хочешь» — зеркало решает само (вправе отдать P: правило асимметрии букв в новой
формулировке), с «полный» — хвостовой P и I; кадры едут вверх объектами; переполнение очереди записи вверх роняет
кадр, ребёнок помнит — следующий кадр I; «освободить» снимает зеркало; вето на создание — предупреждение."""
import asyncio

from kernel.channels.kinds import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, REQUEST_ANY, REQUEST_FULL,
                                   CaptureCommand)
from kernel.events import FORM_SYNC, HandlerResult
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.snapshots import CAPTURE_CONTEXT_CREATING, FRAME_I, FRAME_P, CaptureSettings
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase, is_child_frame
from tests.contract.kernel.snapshots._support import as_module, frame_records, module_state
from tests.contract.kernel.process_rooms._support import PROTOCOL_NATIVE, wait_until_async

CONTEXT = 'capture_1992'


def _settings(**changes):
    values = dict(through=True, notifications=False, module_state=False)
    values.update(changes)
    return CaptureSettings(**values)


class MirrorContextsTest(CascadeAsyncContractCase):
    async def _child(self, **overrides):
        kernel, parent = self.make_cascade_kernel(uplink=PROTOCOL_NATIVE, **overrides)
        room_id, root_id = self.room(kernel)
        return kernel, parent, room_id, root_id

    async def _frame(self, parent, kind=None):
        unit = await parent.next_unit_async(is_child_frame(kind, CONTEXT))
        self.assertIsNotNone(unit, f'кадр {kind or "любой"} от ребёнка не пришёл')
        return unit.value

    def _records(self, frame, label):
        return [v for v in self.unpack(frame.data) if getattr(v, 'label', None) == label]

    async def test_create_is_idempotent_and_the_mirror_belongs_to_the_kernel(self):
        kernel, parent, room_id, root_id = await self._child()
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.contexts_count() == 1))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        # Команды зеркала исполняются строго по очереди одним исполнителем: «обновить», разобранное после повтора
        # «создать», доказывает, что повтор уже разобран (шлагбаум вместо сна на 0,2 с).
        parent.send_object(CaptureCommand(CONTEXT, ACTION_UPDATE, changes={'facts_period': 0.25}))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.mirror_context(CONTEXT).settings.facts_period == 0.25))
        self.assertEqual(kernel.snapshots.contexts_count(), 1, 'повтор «создать» — тишина')
        mirror = kernel.snapshots.mirror_context(CONTEXT)
        self.assertEqual(mirror.owner, 'kernel')
        self.assertTrue(mirror.settings.through)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_RELEASE))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.contexts_count() == 0))
        self.assertIsNone(kernel.snapshots.mirror_context(CONTEXT))
        self.assert_no_warnings(kernel)

    async def test_any_lets_the_mirror_decide_and_full_sends_tail_and_i(self):
        kernel, parent, room_id, root_id = await self._child()
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        first = await self._frame(parent, FRAME_I)
        self.assertEqual((first.number, first.base, first.token), (1, None, None))
        header = frame_records.parse_header(self.unpack(first.data)[0])
        self.assertEqual(header.kind, FRAME_I)
        self.assertIsNone(header.coherence)
        self.add(kernel, root_id, 'после первого')
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        delta = await self._frame(parent, FRAME_P)
        self.assertEqual((delta.number, delta.base), (2, 1))
        self.assertEqual(len(self._records(delta, frame_records.LABEL_MESSAGE_ADDED)), 1,
                         '«какой хочешь» — зеркало вправе отдать P (асимметрия букв снята)')
        self.add(kernel, root_id, 'перед полным')
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_FULL))
        tail = await self._frame(parent, FRAME_P)
        full = await self._frame(parent, FRAME_I)
        self.assertEqual((tail.number, tail.base, full.number), (3, 2, 4), 'хвостовой P идёт первым, затем I')
        self.assertEqual(len(self._records(full, frame_records.LABEL_ACTIVITY)), 2)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_UPDATE, changes={'facts_period': 0.25}))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.mirror_context(CONTEXT).settings.facts_period == 0.25))
        parent.send_object(CaptureCommand('capture_nobody', ACTION_CAPTURE, request=REQUEST_ANY))
        # Шлагбаум: «снять» для известного зеркала идёт в той же очереди после команды незнакомому; кадр известного
        # пришёл — значит, незнакомая разобрана, и всё, что она могла отправить, уже стоит в потоке перед ним.
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        await self._frame(parent, FRAME_P, )
        self.assertEqual([u for u in await parent.units_async(0) if is_child_frame()(u)], [],
                         'команда незнакомому зеркалу — тишина')
        self.assert_no_warnings(kernel)

    async def test_full_queue_up_drops_the_frame_and_the_next_one_is_an_i(self):
        kernel, parent, room_id, root_id = await self._child(snapshot_child_frame_queue=1)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        await self._frame(parent, FRAME_I)
        parent.endpoint.counterpart.write_gate = False
        for index in range(3):
            self.add(kernel, root_id, f'сообщение {index}')
            parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
            await wait_until_async(lambda: False, 0.15)
        warnings = self.notifications(kernel, 'snapshots.child_frame_dropped', SEVERITY_WARNING)
        self.assertGreaterEqual(len(warnings), 1, 'очередь записи вверх полна — кадр уронен, об этом сказано')
        parent.endpoint.counterpart.write_gate = True
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        kinds = []
        while True:
            unit = await parent.next_unit_async(is_child_frame(None, CONTEXT), 1.0)
            if unit is None:
                break
            kinds.append(unit.value.kind)
        self.assertEqual(kinds[-1], FRAME_I, 'ребёнок помнит, что уронил: следующий его кадр — честный I')
        self.assertLess(len(kinds), 4, 'уроненный кадр не доехал')

    async def test_frame_larger_than_a_transport_unit_is_dropped_loudly(self):
        kernel, parent, room_id, root_id = await self._child(transport_max_unit_bytes=600)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.add(kernel, root_id, 'x' * 2000)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        self.assertTrue(await wait_until_async(
            lambda: bool(self.notifications(kernel, 'snapshots.child_frame_dropped', SEVERITY_WARNING))))
        self.assertEqual([u for u in await parent.units_async(0.2) if is_child_frame()(u)], [])

    async def test_veto_on_mirror_creation_is_a_warning_not_a_crash(self):
        kernel, parent, room_id, root_id = await self._child()
        with as_module('guard'):
            kernel.events.kernel_subscribe_atomic(CAPTURE_CONTEXT_CREATING,
                                                  lambda payload: HandlerResult.veto('не сейчас'), FORM_SYNC)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.assertTrue(await wait_until_async(
            lambda: bool(self.notifications(kernel, 'snapshots.mirror_vetoed', SEVERITY_WARNING))))
        self.assertEqual(kernel.snapshots.contexts_count(), 0)

    async def test_a_failing_command_is_an_error_notification_not_silence(self):
        kernel, parent, room_id, root_id = await self._child()
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.contexts_count() == 1))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_UPDATE, changes={'no_such_setting_0905': 1}))
        self.assertTrue(await wait_until_async(
            lambda: bool(self.notifications(kernel, 'snapshots.mirror_failed', SEVERITY_ERROR))),
            'упавшая команда каскада обязана родить ERROR, а не умереть молча в задаче цикла')
        errors = self.notifications(kernel, 'snapshots.mirror_failed', SEVERITY_ERROR)
        self.assertIn(ACTION_UPDATE, str(errors[0].payload))
        self.assertIn(CONTEXT, str(errors[0].payload))
        self.assertEqual(kernel.snapshots.contexts_count(), 1, 'зеркало живёт дальше')

    async def test_mirror_capture_info_carries_the_cascade_id_and_the_kernel_as_owner(self):
        kernel, parent, room_id, root_id = await self._child(strict_errors=False)   # snap_broken набора падает нарочно
        self.load(kernel, 'stateful')
        state = module_state('snap_counter')
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings(module_state=True)))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_FULL))
        await self._frame(parent, FRAME_I)
        info = state.I_CALLS[-1][3]
        self.assertEqual(info.cascade_id, CONTEXT, 'у зеркала id каскада — id головного контекста')
        self.assertNotEqual(info.context_id, CONTEXT, 'а свой id — свой')
        self.assertEqual(info.owner, 'kernel')
        self.assertTrue(info.through)

    async def test_commands_on_a_channel_down_and_frames_on_the_channel_up_are_misrouted(self):
        kernel, parent, room_id, root_id = await self._child()
        _down, child = self.world(kernel, 'down')
        child.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.assertTrue(await wait_until_async(
            lambda: bool(self.notifications(kernel, 'snapshots.cascade_misrouted', SEVERITY_WARNING))))
        self.assertEqual(kernel.snapshots.contexts_count(), 0, 'команда снизу зеркала не рождает')
