# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мета результата эффектора (решение владельца 26.10): чанк, рождённый телом эффектора, приезжает в процесс системы со
своей метой — сырьё несёт в ней размеры (навык effectors §5). Писатель ключей модульных областей — модуль-владелец
эффектора: тело в воркере пишет под ядром, в процессе — под кадром вызывающего, ни то ни другое не писатель."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Field, Processor
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within


def _raw(chunk):
    return {(key.area, key.name, key.owner): value for key, value in chunk.meta.all_pairs_raw()}


class ResultMetaTest(MultimodalAsyncCase):
    async def test_meta_of_a_pool_result_arrives_with_the_effector_owner(self):
        kernel = self.make_kernel()
        decoder = self.register(kernel, self.decoder('decoder_test_meta', session=samples.MetaDecoder))
        packed = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'abc', type_hint='test/packed')
        with as_module('caller'):
            result = await within(decoder.invoke_async(packed))
        self.assertEqual(bytes(result.try_read(0, 3)), b'abc')
        self.assertEqual(_raw(result), {('semilocal', 'demo.width', 'demo'): 3, ('global', 'demo_tag', None): 'raw'})

    async def test_intermediate_binary_retains_producer_ownership(self):
        kernel = self.make_kernel()
        self.register(kernel, self.decoder('decoder_test_meta', session=samples.MetaDecoder))
        self.register(kernel, Processor(name='processor_test_identity', session=samples.Identity, types=('test/raw',),
                                        execution=EXECUTION_POOL_ONLY, max_duration=5), module='consumer')
        packed = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'abc', type_hint='test/packed')
        chain = kernel.multimodal.kernel_build_chain_atomic(('decoder_test_meta', 'processor_test_identity'))
        with as_module('caller'):
            for fuse in (False, True):
                result = await within(chain.run_async(packed, fuse=fuse))
                self.assertEqual(bytes(result.try_read(0, 3)), b'abc')
                self.assertEqual(_raw(result), {('semilocal', 'demo.width', 'demo'): 3, ('global', 'demo_tag', None): 'raw'})

    async def test_meta_of_an_in_process_text_result_gets_the_effector_owner(self):
        kernel = self.make_kernel()
        marker = self.register(kernel, Processor(name='processor_text_mark', session=samples.MetaText,
                                                 types=('text/plain',), max_duration=9.05,
                                                 parameters=(Field('same', 'bool', default=False),)))
        with as_module('caller'):
            ok, result = marker.try_invoke(self.text('ab'))
        self.assertTrue(ok)
        self.assertEqual(result.text, 'AB')
        self.assertEqual(_raw(result), {('semilocal', 'demo.mark', 'demo'): 1})

    async def test_an_input_returned_as_is_stays_the_same_chunk(self):
        kernel = self.make_kernel()
        marker = self.register(kernel, Processor(name='processor_text_mark', session=samples.MetaText,
                                                 types=('text/plain',), max_duration=9.05,
                                                 parameters=(Field('same', 'bool', default=False),)))
        chunk = self.text('ab')
        identifier = chunk.id
        with as_module('caller'):
            ok, result = marker.try_invoke(chunk, {'same': True})
        self.assertTrue(ok)
        self.assertIs(result, chunk)
        self.assertEqual(result.id, identifier)

    async def test_a_result_without_meta_is_unchanged(self):
        kernel = self.make_kernel()
        decoder = self.register(kernel, self.decoder())
        packed = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'xy', type_hint='test/packed')
        result = await within(decoder.invoke_async(packed))
        self.assertEqual(bytes(result.try_read(0, 2)), b'yx')
        self.assertEqual(_raw(result), {})

    async def test_foreign_meta_of_an_unaddressed_input_is_not_taken_over(self):
        from kernel.entities.meta import AREA_SEMILOCAL
        kernel = self.make_kernel()
        marker = self.register(kernel, Processor(name='processor_text_mark', session=samples.MetaText,
                                                 types=('text/plain',), max_duration=9.05,
                                                 parameters=(Field('same', 'bool', default=False),)))
        chunk = self.text('ab')
        with as_module('other'):
            chunk.meta.set(AREA_SEMILOCAL, 'other.tag', 7)
        with as_module('caller'):
            ok, result = marker.try_invoke(chunk, {'same': True})
        self.assertIs(result, chunk)
        self.assertEqual(_raw(result), {('semilocal', 'other.tag', 'other'): 7})
