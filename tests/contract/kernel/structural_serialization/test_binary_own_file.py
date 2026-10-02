# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.5 и §3.7: холодный чанк (тело в собственном файле системы) — ссылкой только получателю без ядра,
с хранимым отпечатком, без чтения тела и под удержанием; удержание не даёт менеджеру блоков удалить файл тела
ни при смерти чанка, ни по бюджету двойников, ни у ошибочного под `raise`; валидатор адресата."""
import gc
import os

from kernel.blocks.model import HOT
from kernel.entities.chunks import PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE
from kernel.serialization.structural import (BODY_BYTES, BODY_FILE_REF, FILE_OWN, LABEL_BINARY_CHUNK_FILE,
                                             LABEL_BINARY_CHUNK_INLINE, RECIPIENT_DURABLE_STORAGE,
                                             RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_PROCESS_WITHOUT_KERNEL,
                                             DetachedUnpackContext, ForeignOwnFileError, KernelUnpackContext,
                                             PackContext, PackModes, PackModesError, PackNeedsAsyncError)
from tests.contract.kernel.structural_serialization._support import (COLD_SIZE, StructuralAsyncContractCase,
                                                                     StructuralContractCase, modes, payload)


def worker_modes(**overrides):
    values = dict(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF, dedup_bodies=False)
    values.update(overrides)
    return modes(**values)


class PackModesValidatorTest(StructuralContractCase):
    def test_own_file_by_reference_only_to_a_process_without_kernel(self):
        PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF)
        for recipient in (RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_DURABLE_STORAGE):
            with self.assertRaises(PackModesError) as caught:
                PackModes(recipient=recipient, own_file_body=BODY_FILE_REF)
            self.assertIn(recipient, str(caught.exception))
        for recipient in (RECIPIENT_PROCESS_WITHOUT_KERNEL, RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_DURABLE_STORAGE):
            PackModes(recipient=recipient, foreign_file_body=BODY_FILE_REF)

    def test_recipient_is_mandatory_and_values_are_checked(self):
        with self.assertRaises((PackModesError, TypeError)):
            PackModes()
        with self.assertRaises(PackModesError):
            PackModes(recipient='mars')
        with self.assertRaises(PackModesError):
            PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body='maybe')
        with self.assertRaises(PackModesError):
            PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, file_ref_threshold=-1)

    def test_threshold_defaults_to_the_kernel_setting(self):
        kernel = self.make_kernel_for_structures()
        self.assertEqual(PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL).file_ref_threshold, None)
        context = PackContext(PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL), kernel=kernel)
        self.assertEqual(context.file_ref_threshold, kernel.settings.structural_file_ref_threshold)
        self.assertEqual(kernel.settings.structural_file_ref_threshold, 4 * 1024 * 1024)


class OwnFileReferenceTest(StructuralAsyncContractCase):
    async def test_reference_carries_stored_fingerprint_reads_nothing_and_holds(self):
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=6, type_hint='application/octet-stream')
        location = chunk.body_location_atomic()
        self.assertEqual(location.placement, PLACEMENT_OWN_FILE)
        self.tamper(location.path)                      # система ещё не заметила: отпечаток у чанка прежний
        reads_before = self.swap_state(kernel).cold_reads
        context = PackContext(worker_modes(), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        result = context.finish_non_atomic()
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_FILE)
        self.assertEqual(self.swap_state(kernel).cold_reads, reads_before, 'укладка ссылкой тело не читает')
        self.assertIsNotNone(result.hold_id)
        self.assertEqual(self.swap_state(kernel).held, 1)
        detached = DetachedUnpackContext().unpack_non_atomic(record)
        carried = detached.body_location_atomic()
        self.assertEqual(carried.placement, PLACEMENT_OWN_FILE)
        self.assertEqual(carried.path, location.path)
        self.assertEqual(carried.fingerprint, location.fingerprint, 'хранимый отпечаток, не свежий stat после подмены')
        self.assertNotEqual(carried.fingerprint[0], os.path.getsize(location.path))
        self.assertEqual(carried.size, COLD_SIZE)
        self.assertEqual(detached.type_hint, 'application/octet-stream')
        kernel.blocks.kernel_release_swap_files_atomic(result.hold_id)
        self.assertEqual(self.swap_state(kernel).held, 0)

    async def test_bytes_mode_reads_the_body_and_carries_no_path(self):
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=7)
        context = PackContext(worker_modes(own_file_body=BODY_BYTES), kernel=kernel)
        with self.assertRaises(PackNeedsAsyncError):
            context.pack_chunk_non_atomic(chunk)
        record = await context.pack_chunk_async(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_INLINE)
        self.assertIsNone(context.finish_non_atomic().hold_id)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertEqual(bytes(await restored.read_all_async()), payload(COLD_SIZE, 7))
        self.assert_no_warnings(kernel)

    async def test_body_below_threshold_travels_inline_despite_reference_mode(self):
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=8)
        context = PackContext(worker_modes(file_ref_threshold=COLD_SIZE + 1), kernel=kernel)
        record = await context.pack_chunk_async(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_INLINE)
        self.assertIsNone(context.finish_non_atomic().hold_id)

    async def test_hot_chunk_with_a_twin_file_travels_as_bytes(self):
        """Нагретый чанк с двойником в свопе — тело в ОЗУ: ссылка на двойник не выдаётся (его перепишут при охлаждении)."""
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=9)
        self.assertTrue((await chunk.request_warm_async()).changed)
        self.assertEqual(chunk.temperature, HOT)
        self.assertEqual(chunk.body_location_atomic().placement, PLACEMENT_IN_MEMORY)
        context = PackContext(worker_modes(), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_INLINE)
        self.assertIsNone(context.finish_non_atomic().hold_id)

    async def test_hold_keeps_the_file_through_death_twin_budget_and_corruption(self):
        kernel = self.make_kernel_for_structures(block_swap_twin_budget=0, block_corrupted_reaction='raise')
        dying = await self.cold_chunk(kernel, seed=10)
        twin = await self.cold_chunk(kernel, seed=11)
        corrupt = await self.cold_chunk(kernel, seed=12)
        context = PackContext(worker_modes(), kernel=kernel)
        paths = [context.pack_chunk_non_atomic(c) for c in (dying, twin, corrupt)]
        paths = [DetachedUnpackContext().unpack_non_atomic(r).body_location_atomic().path for r in paths]
        hold = context.finish_non_atomic().hold_id
        # Смерть чанка: надгробие под удержанием ждёт.
        del dying
        gc.collect()
        # Нагрев при нулевом бюджете двойников: двойник под удержанием не удаляется.
        self.assertTrue((await twin.request_warm_async()).changed)
        # Ошибочный под raise: своп-файл под удержанием не выбрасывается.
        self.tamper(paths[2])
        with self.assertRaises(Exception):
            await corrupt.read_all_async()
        self.assertTrue(corrupt.is_corrupted)
        await self.cycle(kernel)
        await self.cycle(kernel)
        for path in paths:
            self.assertTrue(os.path.exists(path), f'под удержанием файл тела живёт: {path}')
        kernel.blocks.kernel_release_swap_files_atomic(hold)
        await self.cycle(kernel)
        await self.cycle(kernel)
        for path in paths:
            self.assertFalse(os.path.exists(path), f'после отпускания уборка догнала: {path}')
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted', 'blocks.file_changed'))

    async def test_hold_is_taken_before_the_body_location_is_asked(self):
        """Порядок «удержание → расположение»: удержание уже живо, когда контекст впервые спрашивает чанк о теле."""
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=13)
        observed = []
        original = type(chunk).body_location_atomic

        def spy(self_chunk):
            observed.append(kernel.blocks.kernel_get_swap_state_atomic().held)
            return original(self_chunk)
        type(chunk).body_location_atomic = spy
        try:
            context = PackContext(worker_modes(), kernel=kernel)
            context.pack_chunk_non_atomic(chunk)
            hold = context.finish_non_atomic().hold_id
        finally:
            type(chunk).body_location_atomic = original
        self.assertEqual(observed, [1])
        kernel.blocks.kernel_release_swap_files_atomic(hold)

    async def test_kernel_receiver_refuses_a_reference_to_another_kernels_own_file(self):
        kernel = self.make_kernel_for_structures()
        chunk = await self.cold_chunk(kernel, seed=14)
        context = PackContext(worker_modes(), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        hold = context.finish_non_atomic().hold_id
        with self.assertRaises(ForeignOwnFileError):
            await KernelUnpackContext(kernel).unpack_async(record)
        with self.assertRaises(ForeignOwnFileError):
            KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertEqual(record.fields[record.fields.index(FILE_OWN)], FILE_OWN)
        kernel.blocks.kernel_release_swap_files_atomic(hold)
