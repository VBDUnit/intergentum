# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.6 и §3.7: вечно холодный чанк из чужого файла — ссылкой любому адресату, без удержания; получатель
с ядром создаёт свой чанк-ссылку и сверяет привезённый отпечаток; файл, изменённый между укладкой и приёмом, —
диагностируемая ошибка передачи, не байты."""

from kernel.entities.chunks import PLACEMENT_FOREIGN_FILE, BinaryChunk
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import (BODY_FILE_REF, FILE_FOREIGN, LABEL_BINARY_CHUNK_FILE,
                                             RECIPIENT_DURABLE_STORAGE, DetachedUnpackContext, ForeignFileChangedError,
                                             KernelUnpackContext, PackContext, PackNeedsAsyncError)
from tests._support import world
from tests.contract.kernel.structural_serialization._support import (LINK_SIZE, StructuralAsyncContractCase, modes,
                                                                     payload)


class ForeignFileReferenceTest(StructuralAsyncContractCase):
    async def test_reference_is_restored_by_a_kernel_receiver_as_a_link_chunk(self):
        kernel = self.make_kernel_for_structures()
        path = self.link_file(seed=20)
        chunk = await self.link_chunk(kernel, path, type_hint='video/mp4', extension='mp4')
        self.assertEqual(chunk.body_location_atomic().placement, PLACEMENT_FOREIGN_FILE)
        context = PackContext(modes(foreign_file_body=BODY_FILE_REF, dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        result = context.finish_non_atomic()
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_FILE)
        self.assertIn(FILE_FOREIGN, record.fields)
        self.assertEqual([h.path for h in result.holds], [path],
                         'ссылка на чужой файл — тоже под скоупом: пока он открыт, система свой лок файла не снимет')
        self.assertEqual(self.swap_state(kernel).held, 1)
        for hold in result.holds:
            hold.release()
        self.assertEqual(self.swap_state(kernel).held, 0)
        (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((record,)))
        with self.assertRaises(PackNeedsAsyncError):
            KernelUnpackContext(kernel).unpack_non_atomic(back)
        restored = await KernelUnpackContext(kernel).unpack_async(back)
        self.assertIsInstance(restored, BinaryChunk)
        self.assertEqual(restored.body_location_atomic().placement, PLACEMENT_FOREIGN_FILE)
        self.assertEqual(restored.body_location_atomic().path, chunk.body_location_atomic().path)
        self.assertEqual(restored.size, LINK_SIZE)
        self.assertEqual(bytes(await restored.read_all_async()), payload(LINK_SIZE, 20))
        self.assertFalse(restored.is_corrupted)
        self.assertEqual(restored.type_hint, 'video/mp4')
        self.assertEqual(restored.id, chunk.id)
        self.assert_no_warnings(kernel)

    async def test_file_changed_between_pack_and_unpack_is_a_transfer_error(self):
        kernel = self.make_kernel_for_structures()
        path = self.link_file(seed=21)
        chunk = await self.link_chunk(kernel, path)
        context = PackContext(modes(foreign_file_body=BODY_FILE_REF, dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        context.finish_non_atomic()
        self.tamper(path)
        with self.assertRaises(ForeignFileChangedError) as caught:
            await KernelUnpackContext(kernel).unpack_async(record)
        self.assertIn(chunk.visible_name, str(caught.exception))
        self.assertIn(path, str(caught.exception))

    async def test_small_file_changed_between_pack_and_unpack_is_a_transfer_error_before_reading(self):
        """ТЗ 1.15ж, пакет 4.4 (SER-03): файл, который у получателя меньше порога и был бы прочитан в память целиком,
        сверяется с отпечатком записи ДО чтения — подменённые байты настоящими не становятся. Пороги у двух систем
        разные (разные машины, разные настройки): ссылку на файл, малый для получателя, даёт и штатная передача."""
        from kernel.serialization.record import Record
        from kernel.serialization.structural.kinds import LABEL_BINARY_CHUNK_FILE
        kernel = self.make_kernel_for_structures()
        big = self.link_file(seed=23)
        chunk = await self.link_chunk(kernel, big)
        context = PackContext(modes(foreign_file_body=BODY_FILE_REF, dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        context.finish_non_atomic()
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_FILE)
        small = self.link_file(name='small.bin', seed=24, size=500)
        stat = world.stat(small)
        fields = list(record.fields)
        fields[4] = 500                                           # размер чанка
        fields[5:11] = ('foreign', small, 500, stat.st_mtime_ns, None, None)
        forged = Record(LABEL_BINARY_CHUNK_FILE, tuple(fields))
        with world.open_file(small, 'r+b') as handle:                        # подмена: размер тот же, байты и время — другие
            handle.write(b'\xff' * 4)
        world.utime(small, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
        held = self.swap_state(kernel).held
        with self.assertRaises(ForeignFileChangedError) as caught:
            await KernelUnpackContext(kernel).unpack_async(forged)
        self.assertIn(small, str(caught.exception))
        self.assertEqual(self.swap_state(kernel).held, held, 'отказ приёма удержаний не оставляет')

    async def test_durable_storage_accepts_foreign_file_references(self):
        kernel = self.make_kernel_for_structures()
        path = self.link_file(seed=22)
        chunk = await self.link_chunk(kernel, path)
        context = PackContext(modes(recipient=RECIPIENT_DURABLE_STORAGE, foreign_file_body=BODY_FILE_REF,
                                    dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_FILE)
        detached = DetachedUnpackContext().unpack_non_atomic(record)
        location = detached.body_location_atomic()
        self.assertEqual(location.placement, PLACEMENT_FOREIGN_FILE)
        self.assertEqual(location.fingerprint, (world.getsize(path), world.stat(path).st_mtime_ns))

    async def test_bytes_mode_reads_the_foreign_file_through_the_chunk(self):
        kernel = self.make_kernel_for_structures()
        path = self.link_file(seed=23)
        chunk = await self.link_chunk(kernel, path)
        context = PackContext(modes(dedup_bodies=False), kernel=kernel)
        record = await context.pack_chunk_async(chunk)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertEqual(bytes(await restored.read_all_async()), payload(LINK_SIZE, 23))
        self.assertEqual(context.finish_non_atomic().holds, (), 'тело ушло байтами — скоупа нет')
