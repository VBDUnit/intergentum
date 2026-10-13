# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.7 (snap-02, snap-03, snap-08): состояние контекста захвата меняется только при успехе и с
версией. База гибнет при исключении атомарной фазы (подписчик «снимки собраны» или «кадр снят» бросил — следующий
кадр честный I); отданными считаются только тела, уцелевшие после цензуры «кадр снят»; команды каскада у зеркала
исполняет одна задача по очереди — кадры вверх строго по возрастанию номера; I под замером, обогнавшее укладку P,
роняет этот P, а его тела отданными не считает (поколение множества отданных тел)."""
import asyncio

from kernel.channels.kinds import ACTION_CAPTURE, ACTION_CREATE, REQUEST_ANY, REQUEST_FULL, CaptureCommand
from kernel.entities.chunks import BinaryChunk
from kernel.events import HandlerResult
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization.structural import LABEL_BODY
from kernel.snapshots import BODIES_EMBED, FRAME_CAPTURED, FRAME_COLLECTED, FRAME_I, FRAME_P, CaptureSettings
from kernel.snapshots.records import BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED, DEFERRED_KNOWN
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase, CascadeContractCase, is_child_frame
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records
from tests.contract.kernel.snapshots.test_bodies import _BodiesMixin
from tests.contract.kernel.snapshots.test_freeze import CONTEXT as FROZEN_CONTEXT, _HolderSideMixin
from tests.contract.kernel.process_rooms._support import PROTOCOL_NATIVE, wait_until_async
from tests.contract.kernel.world_lock._support import WAVE_DONE, token_bytes

CONTEXT = 'capture_1992_09'


def _settings(**changes):
    values = dict(through=True, notifications=False, module_state=False)
    values.update(changes)
    return CaptureSettings(**values)


class AtomicPhaseFailureTest(SnapshotsContractCase):
    """snap-02: исключение атомарной фазы — база контекста погибла, следующий кадр — I."""

    def _bomb(self, kernel, event):
        bombs = [RuntimeError('подписчик упал 0905')]

        def handler(payload):
            if bombs:
                raise bombs.pop()
        self.subscribe(kernel, event, handler, module='watcher')

    def _assert_recovers_with_an_i(self, kernel, context, root_id, text):
        self.assertIsNone(context.try_capture_p_frame(), 'атомарная фаза упала — базы нет, P дать нельзя')
        whole = context.capture_frame()
        self.assertEqual(whole.kind, FRAME_I)
        self.assertIn(text, self.feed_texts(self.activity_record(whole, root_id)))
        self.add(kernel, root_id, 'после восстановления')
        delta = context.try_capture_p_frame()
        self.assertEqual((delta.kind, delta.base), (FRAME_P, whole.number), 'после I база снова есть')
        self.assertEqual(len(self.records(delta, frame_records.LABEL_MESSAGE_ADDED)), 1)

    def test_a_raising_collected_subscriber_in_the_p_phase_kills_the_base(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'до падения')
        self._bomb(kernel, FRAME_COLLECTED)
        with self.assertRaises(RuntimeError):
            context.try_capture_p_frame()
        self._assert_recovers_with_an_i(kernel, context, root_id, 'до падения')

    def test_a_raising_collected_subscriber_in_the_i_phase_leaves_no_base_behind(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'до падения')
        context = self.context(kernel)
        self._bomb(kernel, FRAME_COLLECTED)
        with self.assertRaises(RuntimeError):
            context.capture_frame()
        self._assert_recovers_with_an_i(kernel, context, root_id, 'до падения')

    def test_a_raising_captured_subscriber_kills_the_base_too(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'до падения')
        self._bomb(kernel, FRAME_CAPTURED)
        with self.assertRaises(RuntimeError):
            context.try_capture_p_frame()
        self._assert_recovers_with_an_i(kernel, context, root_id, 'до падения')


class CensoredBodiesTest(_BodiesMixin, SnapshotsContractCase):
    """snap-08: отданным считается тело, уцелевшее в кадре после подмены «кадр снят», а не уложенное."""

    def test_a_body_censored_out_of_the_frame_is_not_counted_as_delivered(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel, bodies=BODIES_EMBED)
        context.capture_frame()
        chunk = self.hot(kernel)
        self.post(kernel, root_id, chunk)
        censoring = [True]

        def censor(payload):
            if censoring:
                kept = tuple(r for r in payload.records
                             if r.label not in (LABEL_BODY, frame_records.LABEL_MESSAGE_ADDED))
                return HandlerResult.substitute(records=kept)
            return None
        self.subscribe(kernel, FRAME_CAPTURED, censor, module='censor')
        censored = context.try_capture_p_frame()
        self.assertEqual(self.bodies(censored), (), 'цензор вырезал сообщение с телом')
        censoring.clear()
        self.post(kernel, root_id, BinaryChunk(chunk._block, kernel.blocks, extension='bin'))
        delta = context.try_capture_p_frame()
        bodies = self.bodies(delta)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(self.body_form(bodies[0]), BODY_PAYLOAD_BYTES,
                         'вырезанное тело до получателя не доехало — отданным не считается, едет байтами')
        self.post(kernel, root_id, BinaryChunk(chunk._block, kernel.blocks, extension='bin'))
        third = context.try_capture_p_frame()
        body = self.bodies(third)[0]
        self.assertEqual((self.body_form(body), body.fields[4][8]), (BODY_PAYLOAD_DEFERRED, DEFERRED_KNOWN),
                         'уцелевшее тело отдано — дальше known')


class MirrorQueueTest(_BodiesMixin, CascadeAsyncContractCase):
    """snap-03: команды каскада у зеркала — очередь и один исполнитель; кадры вверх по возрастанию номера."""

    async def _child(self):
        kernel, parent = self.make_cascade_kernel(uplink=PROTOCOL_NATIVE)
        room_id, root_id = self.room(kernel)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CREATE, settings=_settings()))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.contexts_count() == 1))
        return kernel, parent, root_id

    async def _frames(self, parent, count):
        out = []
        while len(out) < count:
            unit = await parent.next_unit_async(is_child_frame(None, CONTEXT), 3.0)
            if unit is None:
                break
            out.append(unit.value)
        return out

    def _bodies_of(self, frame):
        return [v for v in self.unpack(frame.data) if getattr(v, 'label', None) == LABEL_BODY]

    async def test_two_any_commands_in_a_row_with_a_cold_body_arrive_in_increasing_order(self):
        kernel, parent, root_id = await self._child()
        cold = await self.cold_chunk(kernel, seed=19)
        self.post(kernel, root_id, cold)
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=REQUEST_ANY))
        frames = await self._frames(parent, 2)
        self.assertEqual([(f.kind, f.number, f.base) for f in frames], [(FRAME_I, 1, None), (FRAME_P, 2, 1)],
                         'I с холодным телом укладывается долго, но P его не обгоняет: один исполнитель, по очереди')
        self.assertEqual([self.body_form(b) for b in self._bodies_of(frames[0])], [BODY_PAYLOAD_BYTES])
        self.assert_no_warnings(kernel)

    async def test_any_and_full_interleaved_give_a_self_sufficient_i(self):
        kernel, parent, root_id = await self._child()
        cold = await self.cold_chunk(kernel, seed=9)
        self.post(kernel, root_id, cold)
        self.post(kernel, root_id, BinaryChunk(cold._block, kernel.blocks, extension='bin'))
        for request in (REQUEST_ANY, REQUEST_FULL, REQUEST_ANY):
            parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request=request))
        frames = await self._frames(parent, 3)
        self.assertEqual([(f.kind, f.number) for f in frames], [(FRAME_I, 1), (FRAME_I, 2), (FRAME_P, 3)])
        for frame in frames[:2]:
            forms = [self.body_form(b) for b in self._bodies_of(frame)]
            self.assertEqual(forms, [BODY_PAYLOAD_BYTES], f'I №{frame.number} самодостаточен: тело байтами, один раз')
        self.assert_no_warnings(kernel)


class FreezeDuringPackingTest(_HolderSideMixin, _BodiesMixin, CascadeContractCase):
    """snap-03, сторона держателя: I под замером обгоняет укладку P — P наверх не едет, его тела не «отданы».
    Шаги исполнителя зеркала вокруг замера воспроизводятся из потока теста: атомарная фаза P прошла, укладка
    завершается уже после «отомри»."""

    def test_a_p_frame_overtaken_by_a_frozen_i_is_dropped_and_its_body_is_not_counted_as_delivered(self):
        kernel, parent, root_id = self._child()
        manager = kernel.snapshots
        mirror = manager.mirror_context(FROZEN_CONTEXT)
        token = token_bytes()
        self._frozen(parent, token)
        self.assertEqual(parent.next_unit(is_child_frame(FRAME_I, FROZEN_CONTEXT)).value.number, 1)
        self.assertIsNotNone(self.wave_from(parent, WAVE_DONE))
        self._thaw(parent, token)
        chunk = self.hot(kernel)
        message_id = self.post(kernel, root_id, chunk)
        captured = manager._capture_p_atomic(mirror)                     # атомарная фаза P №2 прошла
        self.assertEqual((captured.kind, captured.number), (FRAME_P, 2))
        with as_module('tester'):
            kernel.activities.kernel_remove_message_atomic(root_id, message_id)
        token = token_bytes()
        self._frozen(parent, token)                                       # мир замер посреди укладки P
        tail = parent.next_unit(is_child_frame(FRAME_P, FROZEN_CONTEXT))
        self.assertEqual((tail.value.number, tail.value.base), (3, 2), 'хвост замера: удаление сообщения')
        frozen = parent.next_unit(is_child_frame(FRAME_I, FROZEN_CONTEXT))
        self.assertEqual(frozen.value.number, 4)
        self.assertEqual([v for v in self.unpack(frozen.value.data) if getattr(v, 'label', None) == LABEL_BODY], [],
                         'сообщение с телом удалено до замера — в I его нет')
        self.assertIsNotNone(self.wave_from(parent, WAVE_DONE))
        self._thaw(parent, token)
        manager._mirrors._send_up(FROZEN_CONTEXT, mirror, mirror._finish(captured))   # укладка P №2 завершилась
        self.assertIsNone(parent.next_unit(is_child_frame(FRAME_P, FROZEN_CONTEXT), 0.3),
                          'P №2 старее отданного I №4 — наверх не едет')
        self.assertTrue(self.notifications(kernel, 'snapshots.stale_frame_dropped', SEVERITY_WARNING))
        self.post(kernel, root_id, BinaryChunk(chunk._block, kernel.blocks, extension='bin'))
        delta = mirror.try_capture_p_frame()
        self.assertEqual((delta.number, delta.base), (5, 4))
        self.assertEqual(self.body_form(self.bodies(delta)[0]), BODY_PAYLOAD_BYTES,
                         'тело уроненного P наверху никто не видел — едет байтами, не known')
        self.assert_no_warnings(kernel, allowed=('snapshots.stale_frame_dropped',))
