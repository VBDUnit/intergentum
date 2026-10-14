# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.24, п.37, §2.7 «Freeze», §3 «1.15д» п.5 (записка §9.5): строго одновременный снимок — `capture_i_frame`
сквозного контекста под грантом мирового лока. Инициатор: четыре такта по дереву операцией лока «сними I зеркала»,
своё I — после кадров детей и до «отомри» (кадры детей лежат в журнале раньше обхода родителя), пометка когерентности в
заголовке; неполный первый такт снимок не отменяет — флаг «не гарантирована», перечень миров без кадра, «отомри» всем,
неответившим — «полный» с пометкой «после таймаута». Держатель (сторона ребёнка): операция ждёт кадров прямых детей с
дедлайном, снимает I зеркала синхронно под своим замком, шлёт кадр вверх с пометкой токена и «сделано»."""
import asyncio

from kernel.channels.kinds import ACTION_CAPTURE, CaptureCommand, ChildFrame
from kernel.notifications import SEVERITY_WARNING
from kernel.snapshots import COHERENCE_AFTER_TIMEOUT, COHERENCE_FROZEN, FRAME_I, FRAME_P, OPERATION_CAPTURE_I
from kernel.snapshots import records as fr
from kernel.world_lock import WorldLockError
from sync.threads import spawn_thread
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase, CascadeContractCase, is_child_frame, is_command
from tests.contract.kernel.snapshots._support import as_module
from tests.contract.kernel.world_lock._support import (LOCK_SETTINGS, QUEUE_TIMEOUT, WAVE_DO, WAVE_DONE, WAVE_FREEZE,
                                                       WAVE_FROZEN, WAVE_THAW, WAVE_THAWED, _WorldLockMixin, register_kernel,
                                                       token_bytes, wave)
from tests.contract.kernel.process_rooms._support import PROTOCOL_NATIVE, wait_until, wait_until_async
from tests.contract.sync._support import deadline_sanity

CONTEXT = 'capture_0905'
CHILD_I = b'\x19\x92' * 8


#: Реестр таймаутов для замера: дедлайн операции больше дедлайна подтверждений — после неполного первого такта у
#: инициатора остаётся время на «делай X» и кадры; инвариант реестра соблюдён: 2.0 > 1.0 + 0.3 + 0.1.
FREEZE_SETTINGS = dict(LOCK_SETTINGS, world_lock_grant_deadline=1.0, world_lock_self_release=2.0)


class _FreezeMixin(_WorldLockMixin):
    def freeze_kernel(self, uplink=None, **overrides):
        values = dict(FREEZE_SETTINGS)
        values.update(overrides)
        kernel, peer = self.make_cascade_kernel(uplink=uplink, **values)
        register_kernel(kernel)
        return kernel, peer

    @staticmethod
    def grant(kernel):
        with as_module('tester'):
            return asyncio.run(kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT))

    @staticmethod
    def carrier(context, token):
        """Снятие под грантом блокирует поток вызывающего (мир стоит) — носитель в отдельном потоке."""
        def body():
            with as_module('tester'):
                return context.capture_i_frame(grant_token=token)
        return spawn_thread(body, sanity=deadline_sanity(), name='carrier')

    def header(self, frame):
        return fr.parse_header(frame.records[0])


class FreezeInitiatorTest(_FreezeMixin, CascadeContractCase):
    def _parent(self, peers=('a', 'b')):
        kernel, _ = self.freeze_kernel()
        worlds = {name: self.world(kernel, name)[1] for name in peers}
        context = self.context(kernel, notifications=False, through=True)
        for peer in worlds.values():
            peer.units(0.1)                                   # «создать» — в сторону
        return kernel, worlds, context

    def _frozen(self, peer, token, name):
        freeze = self.wave_from(peer, WAVE_FREEZE)
        self.assertEqual(freeze.value.payload['token'], token.value)
        peer.send_object(wave(WAVE_FROZEN, token=token.value, world=[name, 1, 1, 1], children=0))

    def _do(self, peer, token, context):
        do = self.wave_from(peer, WAVE_DO)
        self.assertIsNotNone(do, '«делай X» после первого такта')
        self.assertEqual(do.value.payload['operation'], OPERATION_CAPTURE_I)
        self.assertEqual(do.value.payload['arguments']['context_id'], context.id)
        self.assertGreater(do.value.payload['arguments']['wait'], 0, 'детям сказано, сколько ждать своих детей')
        return do

    def test_frozen_i_carries_the_children_frames_and_a_strict_coherence_mark(self):
        kernel, worlds, context = self._parent()
        token = self.grant(kernel)
        carrier = self.carrier(context, token)
        for name, peer in worlds.items():
            self._frozen(peer, token, name)
        for name, peer in worlds.items():
            self._do(peer, token, context)
            peer.send_object(ChildFrame(context.id, FRAME_I, 1, None, CHILD_I, token.value))
            peer.send_object(wave(WAVE_DONE, token=token.value, world=[name, 1, 1, 1], result={'number': 1, 'missing': []}))
        for name, peer in worlds.items():
            self.assertIsNotNone(self.wave_from(peer, WAVE_THAW), '«отомри» после своего I')
            peer.send_object(wave(WAVE_THAWED, token=token.value, world=[name, 1, 1, 1]))
        tail, main = carrier.result(deadline_sanity())
        self.assertIsNone(tail, 'первый кадр контекста — хвоста нет')
        self.assertEqual(main.kind, FRAME_I)
        nested = [r for r in main.records if r.label == fr.LABEL_CHILD_FRAME]
        self.assertEqual(sorted(fr.child_frame_room(r) for r in nested), ['a', 'b'],
                         'кадры детей легли в журнал раньше обхода родителя: они в его I')
        self.assertEqual(self.header(main).coherence, (COHERENCE_FROZEN, True, ()))
        self.assertEqual([c for peer in worlds.values() for c in self.commands(peer, 0.2)], [],
                         'под freeze детям команда «снять» не шлётся — их кадры снял держатель')
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'после замера')
        routine = context.try_capture_p_frame()
        self.assertIsNone(self.header(routine).coherence, 'рутинный кадр — без пометки')
        self.assertEqual([r for r in routine.records if r.label == fr.LABEL_CHILD_FRAME], [],
                         'кадры детей замера не повторяются: курсор сдвинут за них')
        self.assert_no_warnings(kernel)

    def test_a_world_that_refuses_the_freeze_is_named_in_the_coherence_mark(self):
        """ТЗ 1.15ж, пакет 1.15 (WL-01): ответ-ошибка на «замри» при снимке (отмены нет) — мир в перечне «без кадра»,
        когерентность не гарантирована, ему — «полный» после «отомри»."""
        kernel, worlds, context = self._parent()
        token = self.grant(kernel)
        carrier = self.carrier(context, token)
        peer_a, peer_b = worlds['a'], worlds['b']
        self.assertIsNotNone(self.wave_from(peer_b, WAVE_FREEZE))
        peer_b.send_object(wave(WAVE_FROZEN, token=token.value, world=['b', 1, 1, 2], error='WorldLockError: занят (0905)'))
        self._frozen(peer_a, token, 'a')
        self._do(peer_a, token, context)
        peer_a.send_object(ChildFrame(context.id, FRAME_I, 1, None, CHILD_I, token.value))
        peer_a.send_object(wave(WAVE_DONE, token=token.value, world=['a', 1, 1, 1], result={'number': 1, 'missing': []}))
        self.assertIsNotNone(self.wave_from(peer_a, WAVE_THAW))
        self.assertIsNotNone(self.wave_from(peer_b, WAVE_THAW), '«отомри» уходит всем, и отказавшему тоже')
        peer_b.send_object(wave(WAVE_THAWED, token=token.value, world=['b', 1, 1, 2], error='NotFrozenError: не замер'))
        peer_a.send_object(wave(WAVE_THAWED, token=token.value, world=['a', 1, 1, 1]))
        _tail, main = carrier.result(deadline_sanity())
        self.assertEqual(self.header(main).coherence, (COHERENCE_FROZEN, False, ('b',)),
                         'отказавший на «замри» мир — в перечне источником своего канала, как и молчавший')
        after = peer_b.next_unit(is_command(ACTION_CAPTURE, context.id))
        self.assertIsNotNone(after, 'отказавшему после «отомри» — «полный»')
        self.assertEqual((after.value.request, after.value.coherence), ('full', COHERENCE_AFTER_TIMEOUT))

    def test_a_silent_world_does_not_abort_the_snapshot_and_gets_full_after_timeout(self):
        kernel, worlds, context = self._parent()
        token = self.grant(kernel)
        carrier = self.carrier(context, token)
        peer_a, peer_b = worlds['a'], worlds['b']
        self.assertIsNotNone(self.wave_from(peer_b, WAVE_FREEZE))      # b молчит: «залочился» не шлёт
        self._frozen(peer_a, token, 'a')
        self._do(peer_a, token, context)
        self.assertIsNotNone(self.wave_from(peer_b, WAVE_DO), '«делай X» уходит всем')
        peer_b.send_object(wave(WAVE_DONE, token=token.value, world=['b', 1, 1, 2], error='NotFrozenError: не замер'))   # 1.15е: незамерший отвечает сразу
        peer_a.send_object(ChildFrame(context.id, FRAME_I, 1, None, CHILD_I, token.value))
        peer_a.send_object(wave(WAVE_DONE, token=token.value, world=['a', 1, 1, 1], result={'number': 1, 'missing': []}))
        self.assertIsNotNone(self.wave_from(peer_a, WAVE_THAW))
        self.assertIsNotNone(self.wave_from(peer_b, WAVE_THAW), '«отомри» уходит всем, и молчавшему тоже')
        peer_b.send_object(wave(WAVE_THAWED, token=token.value, world=['b', 1, 1, 2], error='NotFrozenError: не замер'))
        peer_a.send_object(wave(WAVE_THAWED, token=token.value, world=['a', 1, 1, 1]))
        _tail, main = carrier.result(deadline_sanity())
        self.assertEqual(self.header(main).coherence, (COHERENCE_FROZEN, False, ('b',)),
                         'снимок собран, когерентность не гарантирована, молчавший мир назван')
        nested = [fr.child_frame_room(r) for r in main.records if r.label == fr.LABEL_CHILD_FRAME]
        self.assertEqual(nested, ['a'])
        after = peer_b.next_unit(is_command(ACTION_CAPTURE, context.id))
        self.assertIsNotNone(after, 'неответившему после «отомри» — «полный»')
        self.assertEqual((after.value.request, after.value.coherence), ('full', COHERENCE_AFTER_TIMEOUT))
        self.assertEqual([c for c in self.commands(peer_a, 0.2) if c.action == ACTION_CAPTURE], [],
                         'ответившему команда не шлётся')
        self.assertTrue(self.notifications(kernel, 'snapshots.freeze_incomplete', SEVERITY_WARNING))
        self.assertFalse(self.notifications(kernel, 'world_lock.aborted'), 'операция не отменена')
        self.assert_no_warnings(kernel, allowed=('snapshots.freeze_incomplete',))

    def test_children_of_children_without_frames_are_named_too(self):
        kernel, worlds, context = self._parent(peers=('a',))
        token = self.grant(kernel)
        carrier = self.carrier(context, token)
        peer = worlds['a']
        self.wave_from(peer, WAVE_FREEZE)
        peer.send_object(wave(WAVE_FROZEN, token=token.value, world=['a', 1, 1, 1], children=1))
        peer.send_object(wave(WAVE_FROZEN, token=token.value, world=['a/grand', 1, 1, 7], children=0))
        self.assertIsNotNone(self.wave_from(peer, WAVE_DO))
        peer.send_object(ChildFrame(context.id, FRAME_I, 1, None, CHILD_I, token.value))
        peer.send_object(wave(WAVE_DONE, token=token.value, world=['a', 1, 1, 1], children=1,                 # перепись: a переслал внуку
                              result={'number': 1, 'missing': ['grand_room']}))
        peer.send_object(wave(WAVE_DONE, token=token.value, world=['a/grand', 1, 1, 7],
                              error='WorldLockError: зеркала capture_0905 нет'))
        self.wave_from(peer, WAVE_THAW)
        _tail, main = carrier.result(deadline_sanity())
        self.assertEqual(self.header(main).coherence, (COHERENCE_FROZEN, False, ('grand_room',)),
                         'ребёнок назвал внука без кадра — имя доезжает до головного')

    def test_freeze_needs_a_through_context_and_a_free_initiator(self):
        kernel, _ = self.freeze_kernel()
        self.world(kernel, 'a')
        plain = self.context(kernel, notifications=False)
        token = self.grant(kernel)
        with self.assertRaises(ValueError):
            plain.capture_i_frame(grant_token=token)
        with self.assertRaises(ValueError):
            plain.capture_i_frame(grant_token=b'\x19\x92')
        through = self.context(kernel, notifications=False, through=True)
        with self.assertRaises(WorldLockError):
            through.capture_i_frame(grant_token=type(token)(token_bytes(), token.deadline))
        self.release(kernel, plain)

    def test_operation_is_registered_by_the_snapshot_subsystem(self):
        kernel, _ = self.freeze_kernel()
        with self.assertRaises(WorldLockError):
            kernel.world_lock.execute_operation(OPERATION_CAPTURE_I, {'context_id': 'capture_nobody', 'wait': 0.0})


class _HolderSideMixin(_FreezeMixin):
    """Сторона ребёнка — синхронно: замерший мир стоит вместе со своим циклом событий (задачи цикла ждут замок у
    держателя), поэтому родителя изображает собеседник на канале вверх, читаемый из потока теста; зеркало создаётся
    швом менеджера (команда «создать» — задача цикла, которого здесь нет)."""

    def _child(self, **overrides):
        kernel, parent = self.freeze_kernel(uplink=PROTOCOL_NATIVE, **overrides)
        room_id, root_id = self.room(kernel)
        mirror = kernel.snapshots.create_mirror_context(CONTEXT, self._mirror())
        self.assertIsNotNone(mirror)
        return kernel, parent, root_id

    @staticmethod
    def _mirror():
        from kernel.snapshots import CaptureSettings
        return CaptureSettings(through=True, notifications=False, module_state=False)

    def _frozen(self, parent, token, wait=0.5):
        parent.send_object(wave(WAVE_FREEZE, token=token, self_release=FREEZE_SETTINGS['world_lock_self_release']))
        self.assertIsNotNone(self.wave_from(parent, WAVE_FROZEN), 'мир замер и доложил')
        parent.send_object(wave(WAVE_DO, token=token, operation=OPERATION_CAPTURE_I,
                                arguments={'context_id': CONTEXT, 'wait': wait}))

    def _thaw(self, parent, token):
        parent.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(parent, WAVE_THAWED))

    def _frame_header(self, unit):
        return fr.parse_header(self.unpack(unit.value.data)[0])


class FreezeHolderSideTest(_HolderSideMixin, CascadeContractCase):
    def test_holder_captures_the_mirror_i_under_its_lock_and_marks_the_frame(self):
        kernel, parent, root_id = self._child()
        self.add(kernel, root_id, 'до замера')
        token = token_bytes()
        self._frozen(parent, token)
        frame = parent.next_unit(is_child_frame(FRAME_I, CONTEXT))
        self.assertIsNotNone(frame, 'кадр зеркала ушёл вверх из потока-держателя')
        self.assertEqual(frame.value.token, token, 'пометка замера — токен лока')
        self.assertEqual(self._frame_header(frame).coherence, (COHERENCE_FROZEN, True, ()))
        done = self.wave_from(parent, WAVE_DONE)
        self.assertEqual(done.value.payload['result'], {'number': 1, 'missing': []})
        self.assertEqual(kernel.lock.current_operation()[0], 'world_lock.freeze', 'замок всё ещё у держателя')
        self._thaw(parent, token)
        self.assertIsNone(kernel.lock.current_operation())
        self.add(kernel, root_id, 'после замера')
        routine = kernel.snapshots.mirror_context(CONTEXT).try_capture_p_frame()
        self.assertIsNone(self.header(routine).coherence, 'рутинный кадр после замера — без пометки')
        self.assert_no_warnings(kernel)

    def test_holder_waits_for_direct_children_and_names_those_without_a_frame(self):
        kernel, parent, root_id = self._child()
        _down, grandchild = self.world(kernel, 'down')
        token = token_bytes()
        self._frozen(parent, token, wait=0.4)
        self.assertIsNotNone(self.wave_from(grandchild, WAVE_FREEZE), '«замри» переслано внуку')
        self.assertIsNone(parent.next_unit(is_child_frame(FRAME_I, CONTEXT), 0.2), 'держатель ждёт кадра внука')
        frame = parent.next_unit(is_child_frame(FRAME_I, CONTEXT))
        self.assertIsNotNone(frame, 'дедлайн ожидания вышел — кадр снят без внука')
        self.assertEqual(self._frame_header(frame).coherence, (COHERENCE_FROZEN, False, ('down',)))
        done = self.wave_from(parent, WAVE_DONE)
        self.assertEqual(done.value.payload['result'], {'number': 1, 'missing': ['down']})
        self._thaw(parent, token)

    def test_grandchild_frame_with_the_token_releases_the_wait_early(self):
        kernel, parent, root_id = self._child()
        _down, grandchild = self.world(kernel, 'down')
        token = token_bytes()
        self._frozen(parent, token, wait=5.0)
        self.assertIsNotNone(self.wave_from(grandchild, WAVE_FREEZE))
        grandchild.send_object(ChildFrame(CONTEXT, FRAME_I, 1, None, CHILD_I, token))
        frame = parent.next_unit(is_child_frame(FRAME_I, CONTEXT), 2.0)
        self.assertIsNotNone(frame, 'кадр внука пришёл — ждать дальше нечего')
        self.assertEqual(self._frame_header(frame).coherence, (COHERENCE_FROZEN, True, ()))
        nested = [v for v in self.unpack(frame.value.data) if getattr(v, 'label', None) == fr.LABEL_CHILD_FRAME]
        self.assertEqual(len(nested), 1, 'кадр внука — внутри кадра ребёнка: I каждого уровня содержит I детей')
        self._thaw(parent, token)
        self.assert_no_warnings(kernel)

    def test_relayed_do_tells_the_grandchild_a_shorter_wait_by_the_recursive_formula(self):
        """Решение архитектора к отчёту 1.15ж, вопрос 1 (вердикт 1.9, пакет 6.2): срок ожидания кадров детей
        пересчитывается на каждой пересылке вниз — `max(W − floor, 0) × factor + floor` от срока родителя; глубины
        знать не нужно, и на глубине срок не падает ниже `floor` (дети не голодают)."""
        kernel, parent, root_id = self._child(snapshot_child_wait_floor=0.905, snapshot_child_wait_factor=0.75)
        _down, grandchild = self.world(kernel, 'down')
        token = token_bytes()
        self._frozen(parent, token, wait=5.0)
        do = self.wave_from(grandchild, WAVE_DO)
        self.assertIsNotNone(do, '«делай X» переслано внуку')
        self.assertAlmostEqual(do.value.payload['arguments']['wait'], (5.0 - 0.905) * 0.75 + 0.905)
        self.assertEqual(do.value.payload['arguments']['context_id'], CONTEXT, 'прочие аргументы — как есть')
        self._thaw(parent, token)

    def test_the_wait_never_drops_below_the_floor(self):
        kernel, parent, root_id = self._child(snapshot_child_wait_floor=0.905, snapshot_child_wait_factor=0.75)
        _down, grandchild = self.world(kernel, 'down')
        token = token_bytes()
        self._frozen(parent, token, wait=0.5)
        do = self.wave_from(grandchild, WAVE_DO)
        self.assertAlmostEqual(do.value.payload['arguments']['wait'], 0.905)
        self._thaw(parent, token)

    def test_unknown_mirror_is_an_error_in_done(self):
        kernel, parent, root_id = self._child()
        token = token_bytes()
        parent.send_object(wave(WAVE_FREEZE, token=token, self_release=FREEZE_SETTINGS['world_lock_self_release']))
        self.assertIsNotNone(self.wave_from(parent, WAVE_FROZEN))
        parent.send_object(wave(WAVE_DO, token=token, operation=OPERATION_CAPTURE_I,
                                arguments={'context_id': 'capture_nobody', 'wait': 0.1}))
        done = self.wave_from(parent, WAVE_DONE)
        self.assertIn('capture_nobody', done.value.payload['error'])
        self.assertIsNone(parent.next_unit(is_child_frame(None, CONTEXT), 0.2), 'кадра нет — зеркала нет')
        self._thaw(parent, token)


class AfterTimeoutCommandTest(_FreezeMixin, CascadeAsyncContractCase):
    async def test_full_after_timeout_marks_the_frame(self):
        """Неответившему после «отомри» уходит «полный» с подсказкой — его I едет рутинно с пометкой «после таймаута»."""
        from kernel.snapshots import CaptureSettings
        kernel, parent = self.freeze_kernel(uplink=PROTOCOL_NATIVE)
        _room_id, root_id = self.room(kernel)
        parent.send_object(CaptureCommand(CONTEXT, 'create', settings=CaptureSettings(through=True, notifications=False,
                                                                                      module_state=False)))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.mirror_context(CONTEXT) is not None))
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request='full', coherence=COHERENCE_AFTER_TIMEOUT))
        frame = await parent.next_unit_async(is_child_frame(FRAME_I, CONTEXT))
        self.assertIsNotNone(frame)
        self.assertEqual(fr.parse_header(self.unpack(frame.value.data)[0]).coherence, (COHERENCE_AFTER_TIMEOUT, False, ()))
        self.assertIsNone(frame.value.token, 'рутинный кадр — без пометки токена')
        self.add(kernel, root_id, 'после')
        parent.send_object(CaptureCommand(CONTEXT, ACTION_CAPTURE, request='any'))
        routine = await parent.next_unit_async(is_child_frame(FRAME_P, CONTEXT))
        self.assertIsNone(fr.parse_header(self.unpack(routine.value.data)[0]).coherence, 'подсказка — на один кадр')
        self.assert_no_warnings(kernel)
