# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.5: политика тел — «вложить» кладёт тело в кадр один раз на блок при двух чанках; «не вкладывать»
— описание с идентификатором и расположением, тело через чтение чанка совпадает байт-в-байт; «больше N» и
«холодные» фильтруют верно; холодный блок при укладке в ОЗУ не поднимается; тело, уже отданное контексту, второй
раз не едет; скоупы отложенных тел закрывает `release()`."""
from kernel.entities.chunks import BinaryChunk
from kernel.entities.message import Message
from kernel.serialization.structural import LABEL_BODY, DetachedBodyAbsentError
from kernel.snapshots.settings import CaptureSettings, CaptureSettingsError
from kernel.snapshots import BODIES_EMBED, BODIES_HOT_ONLY, BODIES_LIMIT, BODIES_SKIP, FRAME_I
from kernel.snapshots.records import BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED, DEFERRED_COLD, DEFERRED_KNOWN, DEFERRED_POLICY
from tests._support import world
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, SnapshotsContractCase, as_module
from tests.contract.kernel.data_units._support import HEADER
from tests.contract.kernel.structural_serialization._support import COLD_SIZE, _StructuralMixin

#: Тело больше шапки блока (64 байта в тестах), меньше порога вечной холодности.
BODY = payload(3000, seed=5)


class _BodiesMixin(_StructuralMixin):
    def hot(self, kernel, data=BODY):
        return self.hot_chunk(kernel, data, extension='bin')

    def post(self, kernel, activity_id, *chunks):
        with as_module('tester'):
            return kernel.activities.kernel_add_message_atomic(activity_id, Message(tuple(chunks)))

    def bodies(self, frame):
        return self.records(frame, LABEL_BODY)

    @staticmethod
    def body_form(record):
        return record.fields[3]

    @staticmethod
    def body_token(record):
        return record.fields[2]

    def _chunks_of(self, values):
        from kernel.entities.chunks import DetachedBinaryChunk
        out = []
        stack = list(values)
        while stack:
            item = stack.pop()
            if isinstance(item, DetachedBinaryChunk):
                out.append(item)
            elif isinstance(item, (tuple, list)):
                stack.extend(item)
            elif hasattr(item, 'fields'):
                stack.extend(item.fields)
            elif hasattr(item, 'chunks_non_atomic'):
                stack.extend(item.chunks_non_atomic())
        return out

class BodyPolicyTest(_BodiesMixin, SnapshotsContractCase):
    def test_embed_puts_one_body_per_block_even_for_two_chunks(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        chunk = self.hot(kernel)
        twin = BinaryChunk(chunk._block, kernel.blocks, extension='bin')          # второй чанк того же тела
        self.post(kernel, root_id, chunk, twin)
        context = self.context(kernel, bodies=BODIES_EMBED)
        frame = context.capture_frame()
        bodies = self.bodies(frame)
        self.assertEqual(len(bodies), 1, 'одно тело на блок')
        self.assertEqual(self.body_form(bodies[0]), BODY_PAYLOAD_BYTES)
        self.assertEqual(bytes(bodies[0].fields[4]), BODY)
        unpacked = self.unpack(frame.bytes)
        chunks = [c for c in self._chunks_of(unpacked)]
        self.assertEqual(len(chunks), 2)
        self.assertEqual({bytes(c.try_read_all_atomic()) for c in chunks}, {BODY}, 'оба чанка читаются с одного тела')
        self.assertEqual(frame.bodies, (), 'отложенных тел нет')

    def test_skip_gives_a_description_and_the_body_is_read_through_the_chunk(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        chunk = self.hot(kernel)
        self.post(kernel, root_id, chunk)
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        bodies = self.bodies(frame)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(self.body_form(bodies[0]), BODY_PAYLOAD_DEFERRED)
        token, size, placement, path, fingerprint, hashes, chunk_size, temperature, reason, head = bodies[0].fields[4]
        self.assertIsNone(head, "шапка — только по опции bodies_head")
        self.assertEqual((size, reason), (len(BODY), DEFERRED_POLICY))
        self.assertEqual(placement, 'in_memory')
        self.assertEqual(len(frame.bodies), 1)
        deferred = frame.bodies[0]
        self.assertEqual((deferred.token, deferred.size, deferred.reason), (token, len(BODY), DEFERRED_POLICY))
        self.assertEqual(bytes(deferred.chunk.try_read_all_atomic()), BODY, 'владелец читает тело через чанк')
        self.assertLess(len(frame.bytes), len(BODY), 'тела в байтах кадра нет')
        frame.release()
        self.assert_no_warnings(kernel)

    def test_limit_filters_by_size(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        small = self.hot(kernel, payload(100, seed=1))
        big = self.hot(kernel, payload(3000, seed=2))
        self.post(kernel, root_id, small, big)
        context = self.context(kernel, bodies=BODIES_LIMIT, bodies_limit=1000)
        frame = context.capture_frame()
        forms = sorted((self.body_form(r), r.fields[4][1] if self.body_form(r) == BODY_PAYLOAD_DEFERRED else len(r.fields[4]))
                       for r in self.bodies(frame))
        self.assertEqual(forms, [(BODY_PAYLOAD_BYTES, 100), (BODY_PAYLOAD_DEFERRED, 3000)])
        frame.release()

    def test_a_body_already_delivered_to_the_context_rides_deferred_as_known(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        chunk = self.hot(kernel)
        self.post(kernel, root_id, chunk)
        context = self.context(kernel, bodies=BODIES_EMBED)
        first = context.capture_frame()
        self.assertEqual(self.body_form(self.bodies(first)[0]), BODY_PAYLOAD_BYTES)
        self.post(kernel, root_id, BinaryChunk(chunk._block, kernel.blocks, extension='bin'))
        delta = context.try_capture_p_frame()
        bodies = self.bodies(delta)
        self.assertEqual(len(bodies), 1)
        self.assertEqual((self.body_form(bodies[0]), bodies[0].fields[4][8]), (BODY_PAYLOAD_DEFERRED, DEFERRED_KNOWN))
        token = self.body_token(self.bodies(first)[0])
        self.assertIsInstance(token, str)
        self.assertEqual((self.body_token(bodies[0]), bodies[0].fields[4][0]), (token, token),
                         'знак тела в записи байтов и в отложенной записи один — получатель разрешает known из кеша')
        tail, full = context.capture_i_frame()
        self.assertEqual(self.body_form(self.bodies(full)[0]), BODY_PAYLOAD_BYTES, 'I самодостаточен: тело снова байтами')
        delta.release()

    def test_frames_with_open_body_scopes_warn_when_forgotten(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        self.post(kernel, root_id, self.hot(kernel))
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1, 'скоуп отложенного тела открыт')
        frame.release()
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        frame.release()

    def test_a_forgotten_frame_is_closed_without_the_kernel_lock_in_the_collector(self):
        """ТЗ 1.15ж, пакет 3.4 (snap-11): финализатор брошенного кадра замков не берёт (его зовёт сборщик в любом
        потоке, в том числе под внутренним замком); скоупы закрывает и предупреждает менеджер при ближайшей отдаче
        кадра."""
        import gc
        from sync.signals import ManualResetEvent
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        self.post(kernel, root_id, self.hot(kernel))
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        release, taken = ManualResetEvent('test.release.snap11'), ManualResetEvent('test.taken.snap11')

        def hold():
            with kernel.lock.held('test.hold_snap11', kernel.lock.default_sanity, None):
                taken.set()
                release.try_wait_for(5.0)
        holder = spawn_thread(hold, sanity=deadline_sanity(), name='holder-snap11')
        self.assertTrue(taken.try_wait_for(2.0))
        started = world.monotonic()
        del frame
        gc.collect()                                          # финализатор — здесь, при замке у чужого потока
        self.assertLess(world.monotonic() - started, 0.5, 'финализатор не ждал KernelLock')
        release.set()
        holder.result(deadline_sanity())
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1, 'скоуп ещё открыт: закроет менеджер')
        context.try_capture_p_frame().release()               # ближайшая отдача кадра разбирает брошенные
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        self.assertEqual(len(self.notifications(kernel, 'snapshots.frame_leaked')), 1)




class ColdBodyTest(_BodiesMixin, SnapshotsAsyncContractCase):
    async def test_hot_only_skips_cold_bodies_and_sync_embed_cannot_lift_them(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        cold = await self.cold_chunk(kernel, seed=3, extension='bin')
        hot = self.hot(kernel)
        self.post(kernel, root_id, cold, hot)
        context = self.context(kernel, bodies=BODIES_HOT_ONLY)
        frame = context.capture_frame()
        forms = {self.body_form(r): r for r in self.bodies(frame)}
        self.assertEqual(set(forms), {BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED})
        self.assertEqual(forms[BODY_PAYLOAD_DEFERRED].fields[4][2], 'own_file')
        self.assertEqual(forms[BODY_PAYLOAD_DEFERRED].fields[4][7], 'cold')
        frame.release()
        sync_context = self.context(kernel, bodies=BODIES_EMBED)
        frame = sync_context.capture_frame()
        deferred = [r for r in self.bodies(frame) if self.body_form(r) == BODY_PAYLOAD_DEFERRED]
        self.assertEqual(len(deferred), 1)
        self.assertEqual(deferred[0].fields[4][8], DEFERRED_COLD, 'синхронная укладка холодное не поднимает')
        frame.release()
        self.assertEqual(self.swap_state(kernel).warms, 0)

    async def test_async_embed_reads_cold_bodies_by_windows_without_warming(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        cold = await self.cold_chunk(kernel, seed=3, extension='bin')
        expected = bytes(await cold.read_all_async())
        self.post(kernel, root_id, cold)
        context = self.context(kernel, bodies=BODIES_EMBED)
        frame = await context.capture_frame_async()
        self.assertEqual(frame.kind, FRAME_I)
        bodies = self.bodies(frame)
        self.assertEqual(self.body_form(bodies[0]), BODY_PAYLOAD_BYTES)
        self.assertEqual(bytes(bodies[0].fields[4]), expected)
        self.assertEqual(frame.bodies, ())
        self.assertEqual(self.swap_state(kernel).warms, 0, 'тело прочитано окнами, нагрева не было')
        self.assertEqual(cold.temperature, 'cold')
        self.assertTrue((await context.try_capture_p_frame_async()).is_degenerate)
        self.assert_no_warnings(kernel)


class BodyHeadTest(_BodiesMixin, SnapshotsAsyncContractCase):
    """Шапка тела в кадре (вердикт архитектора к отчёту 1.15б): по опции `bodies_head` отложенное тело везёт первые байты
    в размер шапки блока — она всегда в ОЗУ у любой температуры, читается синхронно, нагрева не требует; контекст без тел
    (GUI, просмотрщик) узнаёт тип файла по сигнатуре. По умолчанию выключено: шапка — дубль начала тела."""

    async def test_head_rides_with_deferred_bodies_only_when_asked(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        small_data = payload(40, seed=7)
        big, small = self.hot(kernel), self.hot(kernel, small_data)
        cold = await self.cold_chunk(kernel, seed=3, extension='bin')
        cold_data = payload(COLD_SIZE, 3)
        self.post(kernel, root_id, big, small, cold)
        warms = kernel.blocks.kernel_get_swap_state_atomic().warms
        context = self.context(kernel, bodies=BODIES_SKIP, bodies_head=True)
        frame = context.capture_frame()
        heads = {record.fields[4][1]: record.fields[4][9] for record in self.bodies(frame)}
        self.assertEqual(heads, {len(BODY): BODY[:HEADER], len(small_data): small_data, COLD_SIZE: cold_data[:HEADER]},
                         'шапка — первые байты тела в размер шапки блока; тело меньше шапки — целиком')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().warms, warms, 'шапка холодного читается без нагрева')
        chunks = {c.size: c for c in self._chunks_of(self.unpack(frame.bytes))}
        self.assertEqual(bytes(chunks[len(BODY)].try_read_atomic(0, 16)), BODY[:16], 'сторона без ядра читает шапку')
        self.assertIsNone(chunks[len(BODY)].try_read_atomic(HEADER - 8, 16), 'за шапкой байтов нет — «не в ОЗУ»')
        with self.assertRaises(DetachedBodyAbsentError):
            await chunks[len(BODY)].read_async(HEADER - 8, 16)
        self.assertEqual(bytes(chunks[len(small_data)].try_read_all_atomic()), small_data, 'тело в шапке — читается целиком')
        frame.release()
        plain = self.context(kernel, bodies=BODIES_SKIP)
        bare = plain.capture_frame()
        self.assertEqual({record.fields[4][9] for record in self.bodies(bare)}, {None}, 'по умолчанию шапки нет')
        bare.release()
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(bodies_head='yes')
        self.assert_no_warnings(kernel)
