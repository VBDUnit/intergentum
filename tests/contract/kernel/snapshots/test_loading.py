# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузка снимка в одном процессе (ТЗ 1.15 §3 «1.15в» п.1–3, 5, 7–9; записка §8): round-trip I-кадра, накат хвоста P
и перемотка, чистота фазы 1, глобальные с префиксом ядра, живые контексты, недостающие тела, параметры загрузки.

Ядро в процессе одно, поэтому «чистое ядро» — это второе ядро после остановки первого в том же тесте; основной
round-trip идёт в одном ядре режимом замещения. Эквивалентность миров проверяется по записям свежего I-кадра
(`world_view`) — данные, не ссылки: так же сравнивался бы снимок, уехавший на другую машину."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.serialization import kernel_serialize_non_atomic
from kernel.snapshots import (BODIES_SKIP, LOAD_ADD, LOAD_REPLACE, SNAPSHOT_LOADED, SNAPSHOT_LOADING, LoadParams,
                              LoadParamsError, MergeRules, SnapshotBodiesMissingError, SnapshotChainError,
                              SnapshotCollisionError, SnapshotMergeRulesError, SnapshotReferenceError,
                              SnapshotUnsupportedError, SnapshotVersionError, MaterializedConsumedError)
from kernel.snapshots.records import FORMAT_VERSION, LABEL_MODULE_STATE, LABEL_TOOL_STATE
from tests.contract.kernel.snapshots._support import (DEADLINE, SnapshotsAsyncContractCase, as_module, body_bytes,
                                                       frame_records, globals_view, module_state, states_view,
                                                       world_view)
from tests.contract.kernel.structural_serialization._support import _StructuralMixin
from tests.golden.snapshots import builders
from tests._support.waiting import SILENCE, wait_until_async

SET = 'restore'


def user_globals(view):
    return {name: value for name, value in view.items() if not name.startswith('kernel_')}


class _LoadingMixin(_StructuralMixin):
    async def rich_world(self, kernel):
        """Мир с агентами, тулами, комнатами, метой всех областей, текстовыми и бинарными чанками, глобальными и
        состоянием модуля: возвращает `(room_id, root_id)` первой комнаты."""
        room_id, root_id = self.room(kernel)
        agent_id = self.agent(kernel, room_id)
        hot = self.hot_chunk(kernel, b'hot body 1992', extension='bin')
        cold = await self.cold_chunk(kernel, seed=9, extension='bin')
        first = self.add(kernel, root_id, 'раз')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(root_id, Message((TextChunk('два'), hot, cold), author=agent_id))
            kernel.activities.kernel_add_message_atomic(agent_id, Message((TextChunk('у агента'),)))
            kernel.activities.kernel_get_activity_meta_atomic(agent_id).set(AREA_SEMILOCAL, 'mark', 'agent')
            kernel.activities.kernel_get_activity_meta_atomic(root_id).set(AREA_GLOBAL, 'role', 'root')
            kernel.activities.kernel_get_message_atomic(root_id, first).meta.set(AREA_SEMILOCAL, 'tag', 'first')
            kernel.globals.kernel_global_set_atomic('snap_g', 1)
        self.launch(kernel, root_id, 'snap_hold')
        self.register_tool_room(kernel, 'tool_room', ())
        from kernel.entities.activity import ToolLaunchParams
        self.launch(kernel, root_id, 'tool_room', (('tool', ToolLaunchParams('snap_hold')),))
        await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 4)
        module_state('snap_restore').COUNT = 5
        module_state('snap_restore').LOG.append('a')
        return room_id, root_id

    async def frame_of(self, kernel, **settings):
        context = self.context(kernel, **settings)
        try:
            return await context.capture_frame_async()
        finally:
            self.release(kernel, context)

    def assert_same_world(self, before, after):
        self.assertEqual(world_view(after), world_view(before))
        self.assertEqual(user_globals(globals_view(after)), user_globals(globals_view(before)))
        self.assertEqual(states_view(after, LABEL_MODULE_STATE), states_view(before, LABEL_MODULE_STATE))
        self.assertEqual(states_view(after, LABEL_TOOL_STATE), states_view(before, LABEL_TOOL_STATE))
        self.assertEqual(sorted(body_bytes(self.unpack(after.bytes))), sorted(body_bytes(self.unpack(before.bytes))))


class RoundTripTest(_LoadingMixin, SnapshotsAsyncContractCase):
    async def test_empty_world_replaces_a_populated_one(self):
        kernel = self.make_snapshot_kernel()
        empty = self.snapshot_i(kernel)
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'лишнее')
        epoch_before = kernel.activities.world_epoch
        outcome = await self.load_world(kernel, empty)
        self.assertEqual(outcome.mode, LOAD_REPLACE)
        self.assertEqual(outcome.activities, 0)
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room_id))
        self.assertNotEqual(kernel.activities.world_epoch, epoch_before, 'замещение сдвигает эпоху мира')
        self.assert_same_world(empty, self.snapshot_i(kernel))
        self.assert_no_warnings(kernel)
        # Записка `design_bootstrap_and_run.md` §2.4: пустой мир без корневой — главной нет, удержание загрузки закрыто,
        # Run кончается сам с кодом 0.
        self.assertIsNone(kernel.activities.kernel_get_main_room_atomic())
        self.assertTrue(await wait_until_async(lambda: not kernel.is_alive()), 'главной нет — Run кончился')
        self.assertEqual(kernel.exit_code, 0)

    async def test_replacing_the_world_hands_the_main_room_to_the_first_poured_root(self):
        kernel = self.make_snapshot_kernel()
        saved_room, _root = self.room(kernel)
        self.room(kernel)
        saved = self.snapshot_i(kernel)
        kernel.activities.kernel_delete_room_long_atomic(self.room(kernel)[0])
        outcome = await self.load_world(kernel, saved)
        self.assertEqual(outcome.mode, LOAD_REPLACE)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), saved_room,
                         'главная — первая корневая, влитая под удержанием загрузки')
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE),
                         'замещение не кончает Run')

    async def test_rich_world_round_trip_in_a_fresh_kernel(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        room_id, root_id = await self.rich_world(kernel)
        before = await self.frame_of(kernel)
        expected_view = world_view(before)
        self.assertGreaterEqual(len(expected_view), 6, 'комната, корневая, агент, тул, комната-тул с корнем')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

        fresh = self.make_snapshot_kernel()
        self.load(fresh, SET)
        state = module_state('snap_restore')
        self.assertEqual(state.COUNT, 0, 'init сбросил состояние — восстановление должно его вернуть')
        outcome = await self.load_world(fresh, before)
        after = await self.frame_of(fresh)
        self.assert_same_world(before, after)
        self.assertEqual(set(world_view(after)), set(expected_view), 'идентификаторы — те же, новых не рождалось')
        self.assertEqual(outcome.activities, len(expected_view))
        self.assertEqual(state.COUNT, 5)
        self.assertEqual(state.LOG, ['a'])
        created = {str(activity_id): (restored, loading) for activity_id, restored, loading in state.CREATED}
        self.assertEqual(set(created), set(expected_view), 'событие создания — на каждую влитую активность')
        self.assertEqual(set(created.values()), {(True, True)}, 'нагрузка несёт restored, флаг загрузки истинен')
        running = {record.tool_name for record in fresh.tools.kernel_get_running_tools_atomic()}
        self.assertIn('snap_hold', running, 'тела воскрешены')
        self.assertFalse(fresh.snapshots.kernel_is_snapshot_loading_atomic())

    async def test_tail_replays_and_rewinds(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        first = self.add(kernel, root_id, 'раз')
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        views = [world_view(self.snapshot_i(kernel))]
        tails = []
        self.add(kernel, root_id, 'два')
        tails.append(context.try_capture_p_frame())
        views.append(world_view(self.snapshot_i(kernel)))
        agent = self.agent(kernel, room_id)
        with as_module('tester'):
            kernel.activities.kernel_get_activity_meta_atomic(root_id).set(AREA_SEMILOCAL, 'mark', 'two')
            kernel.activities.kernel_append_chunk_atomic(root_id, first, TextChunk('+'))
        self.add(kernel, agent, 'агент')
        tails.append(context.try_capture_p_frame())
        views.append(world_view(self.snapshot_i(kernel)))
        with as_module('tester'):
            kernel.activities.kernel_remove_message_atomic(root_id, first)
            kernel.activities.kernel_get_activity_meta_atomic(root_id).delete(AREA_SEMILOCAL, 'mark')
        tails.append(context.try_capture_p_frame())
        views.append(world_view(self.snapshot_i(kernel)))
        self.release(kernel, context)
        self.assertTrue(all(tail is not None and not tail.is_degenerate for tail in tails))
        for k in (3, 1, 0, 2):
            await self.load_world(kernel, base, tails[:k])
            self.assertEqual(world_view(self.snapshot_i(kernel)), views[k], f'I + первые {k} из 3')

    async def test_tail_with_text_extension_replays_to_the_same_world(self):
        """ТЗ §2.5а (1.15г): хвост с записью «чанк дописан текстом» накатывается в тот же мир — id чанков те же."""
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        message_id = self.add(kernel, root_id, 'старт')
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +1'), concatenate=True)
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +2'), concatenate=True)
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk('код', type_hint='text/x-code'))
        tail = context.try_capture_p_frame()
        self.release(kernel, context)
        self.assertEqual(len(self.records(tail, frame_records.LABEL_MESSAGE_TEXT_EXTENDED)), 1)
        expected = world_view(self.snapshot_i(kernel))
        await self.load_world(kernel, base, (tail,))
        self.assertEqual(world_view(self.snapshot_i(kernel)), expected)
        message = kernel.activities.kernel_get_message_atomic(root_id, message_id)
        self.assertEqual([chunk.text for chunk in message.chunks_non_atomic()], ['старт +1 +2', 'код'])

    async def test_tail_chain_is_checked(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        self.add(kernel, root_id, 'раз')
        first = context.try_capture_p_frame()
        self.add(kernel, root_id, 'два')
        second = context.try_capture_p_frame()
        self.release(kernel, context)
        with self.assertRaises(SnapshotChainError):
            await self.materialize(kernel, base, (second,))
        with self.assertRaises(SnapshotChainError):
            await self.materialize(kernel, first, ())
        with self.assertRaises(SnapshotChainError):
            await self.materialize(kernel, base, (first, first))

    async def test_loading_events_and_flag(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        room_id, root_id = self.room(kernel)
        frame = self.snapshot_i(kernel)
        seen = []
        self.subscribe(kernel, SNAPSHOT_LOADING, lambda payload: seen.append(('loading', payload)))
        self.subscribe(kernel, SNAPSHOT_LOADED, lambda payload: seen.append(('loaded', payload)))
        outcome = await self.load_world(kernel, frame)
        self.assertEqual([name for name, _ in seen], ['loading', 'loaded'])
        loading, loaded = seen[0][1], seen[1][1]
        self.assertEqual((loading.mode, loading.activities, loading.tail_frames), (LOAD_REPLACE, 2, 0))
        self.assertEqual(loaded.epoch, kernel.activities.world_epoch)
        self.assertEqual(loaded.world, tuple(kernel.globals.store_identity))
        self.assertEqual(loaded.activities, outcome.activities)
        self.assertTrue(state.LOADING[0][1] and state.LOADED[0][1], 'флаг загрузки истинен в синхронных подписках')
        self.assertFalse(kernel.snapshots.kernel_is_snapshot_loading_atomic())

    async def test_materialized_world_is_poured_once(self):
        kernel = self.make_snapshot_kernel()
        frame = self.snapshot_i(kernel)
        materialized = await self.materialize(kernel, frame)
        self.set_snapshot(kernel, materialized)
        with self.assertRaises(MaterializedConsumedError):
            self.set_snapshot(kernel, materialized)

    async def test_concatenate_text_option(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        with as_module('tester'):
            message_id = kernel.activities.kernel_add_message_atomic(
                root_id, Message((TextChunk('a'), TextChunk('b'), TextChunk('c'))))
        frame = self.snapshot_i(kernel)
        await self.load_world(kernel, frame, params=LoadParams(concatenate_text=True))
        message = kernel.activities.kernel_get_message_atomic(root_id, message_id)
        self.assertEqual([chunk.text for chunk in message.chunks_non_atomic()], ['abc'])
        await self.load_world(kernel, frame)
        message = kernel.activities.kernel_get_message_atomic(root_id, message_id)
        self.assertEqual([chunk.text for chunk in message.chunks_non_atomic()], ['a', 'b', 'c'])


class PhaseOneTest(_LoadingMixin, SnapshotsAsyncContractCase):
    """Фаза 1 мир не трогает: отказ оставляет мир байт-в-байт как был."""

    def _crafted(self, *records, kind='I', number=1, base=None, format_version=FORMAT_VERSION):
        header = builders._header(kind, number, base)
        fields = list(header.fields)
        fields[1] = format_version
        return kernel_serialize_non_atomic((type(header)(header.label, tuple(fields)),) + records)

    async def test_foreign_version_is_refused_without_mutation(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'раз')
        before = world_view(self.snapshot_i(kernel))
        mutations = kernel.activities.mutation_count
        with self.assertRaises(SnapshotVersionError):
            await self.materialize(kernel, self._crafted(format_version=FORMAT_VERSION + 1))
        self.assertEqual(kernel.activities.mutation_count, mutations)
        self.assertEqual(world_view(self.snapshot_i(kernel)), before)

    async def test_dangling_reference_is_refused_with_list(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        before = world_view(self.snapshot_i(kernel))
        orphan = frame_records.activity(builders.ROOT_ID, 'agent', None, builders.ROOM_ID, None, None, (), False,
                                        builders.WHEN, (), True, builders._meta(), frame_records.feed(0, ()), None,
                                        None)
        with self.assertRaises(SnapshotReferenceError) as caught:
            await self.materialize(kernel, self._crafted(orphan))
        self.assertIn(builders.ROOM_ID, str(caught.exception))
        self.assertEqual(world_view(self.snapshot_i(kernel)), before)

    async def test_chunk_without_id_is_warned_and_gets_an_id(self):
        """ТЗ 1.15ж, пакет 6.8 (вердикт 7.3(а)): кадр, где у чанка ленты нет id (сторона без ядра id не рождает), —
        WARNING при загрузке, а id чанку рождает генератор при входе в ленту."""
        from kernel.notifications import SEVERITY_WARNING
        from kernel.serialization.structural import PackContext
        kernel = self.make_snapshot_kernel()
        context = PackContext(builders._modes())
        message = builders._message(context, builders.MESSAGE_ID, TextChunk('без id 1992'))
        root = frame_records.activity(builders.ROOT_ID, 'agent', builders.ROOM_ID, builders.ROOM_ID, None, None, (),
                                      False, builders.WHEN, (), True, builders._meta(),
                                      frame_records.feed(1, (message,)), None, None)
        room = frame_records.activity(builders.ROOM_ID, 'room', None, None, None, None, (), False, builders.WHEN, (),
                                      False, builders._meta(), None, builders.ROOT_ID, 'local')
        frame = self._crafted(room, root)
        await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_REPLACE))
        codes = [n.code for n in kernel.notifications.ring_snapshot() if n.severity == SEVERITY_WARNING]
        self.assertIn('snapshots.chunk_without_id', codes)
        from kernel.entities.identifiers import AgentActivityId, MessageId
        loaded = kernel.activities.kernel_get_message_atomic(AgentActivityId(builders.ROOT_ID),
                                                             MessageId(builders.MESSAGE_ID))
        self.assertTrue(loaded.chunks_non_atomic()[0].identifier_generated)

    async def test_remote_shell_with_its_root_in_the_parent_frame_is_a_broken_reference(self):
        """1.15д: оболочка процессной комнаты в кадре родителя едет без корневой — та живёт в ребёнке (ТЗ §1 п.33);
        корневая рядом с оболочкой — порванная ссылка, не «неподдерживаемое»."""
        kernel = self.make_snapshot_kernel()
        root = frame_records.activity(builders.ROOT_ID, 'agent', builders.ROOM_ID, builders.ROOM_ID, None, None, (),
                                      False, builders.WHEN, (), True, builders._meta(), frame_records.feed(0, ()),
                                      None, None)
        room = frame_records.activity(builders.ROOM_ID, 'room', None, None, None, None, (), False, builders.WHEN, (),
                                      False, builders._meta(), None, builders.ROOT_ID, 'process')
        with self.assertRaises(SnapshotReferenceError):
            await self.materialize(kernel, self._crafted(room, root))

    async def test_collision_between_phases_refuses_phase_two(self):
        """Между фазами идентификаторы снимка заняли чужие активности (тот же id, другое время создания — не
        тождество по вердикту В-1), а карты переименования нет: отказ до первой записи."""
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        frame = self.snapshot_i(kernel)
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        params = LoadParams(mode=LOAD_ADD, merge=MergeRules())
        materialized = await self.materialize(kernel, frame, params=params)
        self.assertEqual(materialized.renames, {}, 'идентификаторы свободны — карта пуста')
        root = frame_records.activity(root_id.value, 'agent', room_id.value, room_id.value, None, None, (), False,
                                      builders.WHEN, (), True, builders._meta(), frame_records.feed(0, ()), None, None)
        room = frame_records.activity(room_id.value, 'room', None, None, None, None, (), False, builders.WHEN, (),
                                      False, builders._meta(), None, root_id.value, 'local')
        await self.load_world(kernel, self._crafted(room, root))   # те же идентификаторы, чужое время создания
        before = world_view(self.snapshot_i(kernel))
        with self.assertRaises(SnapshotCollisionError) as caught:
            self.set_snapshot(kernel, materialized, params)
        self.assertIn(room_id.value, str(caught.exception))
        self.assertEqual(world_view(self.snapshot_i(kernel)), before, 'отказ до первой записи')

    async def test_add_into_populated_world_requires_merge_rules(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        frame = self.snapshot_i(kernel)
        with self.assertRaises(SnapshotMergeRulesError):
            await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_ADD))

    def test_load_params_are_checked_at_birth(self):
        with self.assertRaises(LoadParamsError):
            LoadParams(mode='sideways')
        with self.assertRaises(LoadParamsError):
            MergeRules(changed='newest')
        with self.assertRaises(LoadParamsError):
            LoadParams(untouched_globals=('a',))
        with self.assertRaises(LoadParamsError):
            LoadParams(module_state='maybe')
        with self.assertRaises(LoadParamsError):
            LoadParams(deadline=0)
        with self.assertRaises(LoadParamsError):
            LoadParams(jitter_threshold=-1)
        params = LoadParams()
        self.assertEqual((params.mode, params.merge, params.untouched_globals, params.module_state),
                         (LOAD_REPLACE, None, frozenset(), 'load'))


class GlobalsTest(_LoadingMixin, SnapshotsAsyncContractCase):
    async def test_kernel_prefix_is_skipped_and_reported(self):
        kernel = self.make_snapshot_kernel()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_g', 1)
        kernel.globals.kernel_pause_world_atomic()
        frame = self.snapshot_i(kernel)
        kernel.globals.kernel_resume_world_atomic()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_g', 2)
        self.assertEqual(globals_view(frame)['kernel_pause'], True, 'снимок честен: пауза в нём есть')
        outcome = await self.load_world(kernel, frame)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_pause'), False, 'пауза из прошлого не действует')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('snap_g'), 1)
        self.assertIn(('kernel_pause', True, False), outcome.skipped_globals)
        self.assertEqual({name for name, _snapshot, _live in outcome.skipped_globals}, {'kernel_pause'},
                         'прочие ядерные переменные снимка совпадают с живыми — не отличия')

    async def test_untouched_set_extends_the_prefix(self):
        kernel = self.make_snapshot_kernel()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_g', 1)
            kernel.globals.kernel_global_set_atomic('snap_h', 10)
        frame = self.snapshot_i(kernel)
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_g', 2)
            kernel.globals.kernel_global_set_atomic('snap_h', 20)
            kernel.globals.kernel_global_set_atomic('snap_live_only', 3)
        outcome = await self.load_world(kernel, frame, params=LoadParams(untouched_globals=frozenset({'snap_g'})))
        self.assertEqual(kernel.globals.kernel_global_get_atomic('snap_g'), 2)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('snap_h'), 10)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('snap_live_only'), 3, 'живые вне снимка остаются')
        self.assertIn(('snap_g', 1, 2), outcome.skipped_globals)


class LiveContextsTest(_LoadingMixin, SnapshotsAsyncContractCase):
    async def test_replace_resets_bases_and_add_does_not(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        frame = self.snapshot_i(kernel)
        watcher = self.context(kernel, notifications=False)
        self.assertEqual(watcher.capture_frame().kind, 'I')
        await self.load_world(kernel, frame)
        self.assertIsNone(watcher.try_capture_p_frame(), 'после замещения базы нет')
        self.assertEqual(watcher.capture_frame().kind, 'I')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertEqual(watcher.capture_frame().kind, 'P')
        await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_ADD, merge=MergeRules()))
        tail = watcher.try_capture_p_frame()
        self.assertIsNotNone(tail)
        self.assertEqual(tail.kind, 'P', 'добавление базы не трогает')
        self.assertEqual(len(self.records(tail, frame_records.LABEL_ACTIVITY_CREATED)), 2)


class MissingBodyTest(_LoadingMixin, SnapshotsAsyncContractCase):
    async def _skipped_frame(self, kernel):
        room_id, root_id = self.room(kernel)
        hot = self.hot_chunk(kernel, b'body that stays home', extension='bin')
        with as_module('tester'):
            message_id = kernel.activities.kernel_add_message_atomic(root_id, Message((hot,)))
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        self.release(kernel, context)
        return frame, root_id, message_id

    async def test_refuse_lists_missing_tokens(self):
        kernel = self.make_snapshot_kernel()
        frame, root_id, message_id = await self._skipped_frame(kernel)
        token = frame.bodies[0].token
        before = world_view(self.snapshot_i(kernel))
        with self.assertRaises(SnapshotBodiesMissingError) as caught:
            await self.materialize(kernel, frame, bodies={})
        self.assertIn(token, str(caught.exception))
        self.assertEqual(world_view(self.snapshot_i(kernel)), before)
        self.assertEqual(self.notifications(kernel, 'blocks.corrupted'), (),
                         'при отказе блоков-заглушек не рождается (ТЗ 1.15ж, пакет 3.4: snap-17)')
        frame.release()

    async def test_bodies_collection_with_bytes_restores_the_body(self):
        kernel = self.make_snapshot_kernel()
        frame, root_id, message_id = await self._skipped_frame(kernel)
        body = frame.bodies[0]
        data = bytes(body.chunk.try_read_all())
        await self.load_world(kernel, frame, bodies={body.token: data})
        frame.release()
        chunk = kernel.activities.kernel_get_message_atomic(root_id, message_id).chunks_non_atomic()[0]
        self.assertEqual(bytes(chunk.try_read_all()), data)

    async def test_corrupted_policy_gives_a_marked_text_block(self):
        kernel = self.make_snapshot_kernel(snapshot_missing_body='corrupted')
        frame, root_id, message_id = await self._skipped_frame(kernel)
        token, size = frame.bodies[0].token, frame.bodies[0].size
        await self.load_world(kernel, frame, bodies={})
        frame.release()
        chunk = kernel.activities.kernel_get_message_atomic(root_id, message_id).chunks_non_atomic()[0]
        self.assertTrue(chunk.is_corrupted)
        self.assertLessEqual(chunk.size, kernel.settings.block_header_size)
        text = bytes(chunk.try_read_all()).decode('utf-8')
        self.assertIn(token, text)
        self.assertIn(str(size), text)
        self.assertIn(token, chunk.corruption_reason)
