# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §2.5: гейты регистрации эффектора — каждый отказ диагностируемый, по одному тесту; реестр, владение,
поиск по шаблону, события."""
from kernel.events import FORM_SYNC
from kernel.multimodal import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Analyzer, Converter,
                               Decoder, EffectorNotRegisteredError, EffectorRegistrationError, Encoder, ExternalClass,
                               Field, Generator, Processor, Schema, UNIVERSAL_BINARY)
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module


class EffectorGatesTest(MultimodalAsyncCase):
    def refused(self, kernel, effector):
        with self.assertRaises(EffectorRegistrationError):
            self.register(kernel, effector)

    async def test_name_convention(self):
        kernel = self.make_kernel()
        self.register(kernel, self.decoder('decoder_image_png'))
        for bad in ('decode_image_png', 'image_png_decoder', 'decoder_image/png', 'Decoder image'):
            self.refused(kernel, self.decoder(bad))
        self.register(kernel, self.processor('processor_image_fit', types=('image/raw',)))
        self.register(kernel, self.processor('extractor_application_zip', types=('application/zip',)))
        self.refused(kernel, self.analyzer('extractor_application_zip'))
        self.register(kernel, self.analyzer('get_image_png_tokens', input_types=('image/png',)))
        self.refused(kernel, self.processor('get_text_plain_tokens'))
        self.refused(kernel, self.decoder('decoder_image_png'))

    async def test_codec_must_be_pool_only(self):
        kernel = self.make_kernel()
        for execution in (EXECUTION_IN_PROCESS_ONLY, EXECUTION_BOTH):
            self.refused(kernel, Decoder(name='decoder_test_packed', session=samples.FakeDecoder,
                                         input_types=('test/packed',), output_types=('test/raw',), execution=execution,
                                         max_duration=9.05))
        self.refused(kernel, Encoder(name='encoder_test_packed', session=samples.FakeEncoder, input_types=('test/raw',),
                                     output_types=('test/packed',), execution=EXECUTION_IN_PROCESS_ONLY,
                                     lossless_compression=True, lossy_compression=False, max_duration=9.05))

    async def test_encoder_requires_compression_flags_converter_requires_pairs(self):
        kernel = self.make_kernel()
        self.refused(kernel, Encoder(name='encoder_test_packed', session=samples.FakeEncoder, input_types=('test/raw',),
                                     output_types=('test/packed',), execution=EXECUTION_POOL_ONLY, max_duration=9.05))
        self.refused(kernel, Converter(name='converter_test_any', session=samples.FakeDecoder, pairs={},
                                       max_duration=9.05))

    async def test_routable_rules(self):
        kernel = self.make_kernel()
        self.refused(kernel, self.decoder(routable=True))                       # без lossy
        self.register(kernel, self.decoder(routable=True, lossy=False))
        self.refused(kernel, self.processor('processor_text_shout', routable=True, lossy=False))
        self.refused(kernel, Analyzer(name='analyzer_any_size', session=samples.SizeAnalyzer, universality=UNIVERSAL_BINARY,
                                      routable=True, lossy=True, max_duration=9.05))
        self.refused(kernel, self.analyzer('analyzer_test_width', routable=True, lossy=True))   # без схемы
        self.register(kernel, self.analyzer('analyzer_test_height', routable=True, lossy=True,
                                            output_schema=Schema((Field('value', 'int'),))))

    async def test_session_class_rules(self):
        kernel = self.make_kernel()
        self.refused(kernel, self.processor('processor_text_mixed', session=samples.Mixed))
        self.refused(kernel, self.processor('processor_text_plain', session=samples.Plain))
        self.refused(kernel, self.processor('processor_text_external',
                                            session=ExternalClass(samples.__name__, 'Upper')))   # внешний — не в пуле
        self.register(kernel, self.processor('processor_text_external_pool', execution=EXECUTION_POOL_ONLY,
                                             session=ExternalClass(samples.__name__, 'Upper')))

    async def test_token_analyzer_is_sync_and_in_process(self):
        kernel = self.make_kernel()
        self.refused(kernel, self.analyzer('get_test_raw_tokens', execution=EXECUTION_POOL_ONLY))
        self.refused(kernel, self.analyzer('get_test_raw_tokens', session=samples.FakeDecoder))  # асинхронный
        self.register(kernel, self.analyzer('get_test_raw_tokens'))

    async def test_generator_and_analyzer_shapes(self):
        kernel = self.make_kernel()
        self.register(kernel, Generator(name='generator_text_painter', session=samples.Painter,
                                        output_types=('text/plain',),
                                        input_schema=Schema((Field('title', 'str'), Field('width', 'float'))),
                                        max_duration=9.05))
        self.refused(kernel, Generator(name='generator_text_empty', session=samples.Painter, output_types=(),
                                       max_duration=9.05))

    async def test_registry_ownership_and_search(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.decoder())
        multimodal = kernel.multimodal
        self.assertTrue(multimodal.kernel_effector_exists_atomic('DECODER_TEST_PACKED'))
        self.assertIs(multimodal.kernel_find_effectors_atomic('decoder_*')[0], effector)
        self.assertIn(effector, multimodal.kernel_get_effectors_atomic())
        self.assertEqual(effector.owner, 'demo')
        with as_module('other'):
            with self.assertRaises(EffectorRegistrationError):
                multimodal.kernel_delete_effector_atomic('decoder_test_packed')
        with as_module('demo'):
            multimodal.kernel_delete_effector_atomic('decoder_test_packed')
        self.assertFalse(multimodal.kernel_effector_exists_atomic('decoder_test_packed'))
        with as_module('demo'):
            with self.assertRaises(EffectorNotRegisteredError):
                multimodal.kernel_delete_effector_atomic('decoder_test_packed')

    async def test_registry_events(self):
        kernel = self.make_kernel()
        seen = []

        def handler(payload):
            seen.append((payload.event, payload.effector, payload.owner))

        with as_module('observer'):
            for name in ('before_kernel_register_effector_atomic', 'after_kernel_register_effector_atomic',
                         'before_kernel_delete_effector_atomic', 'after_kernel_delete_effector_atomic'):
                kernel.events.kernel_subscribe_atomic(name, handler, FORM_SYNC)
        self.register(kernel, self.decoder())
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('decoder_test_packed')
        self.assertEqual([event for event, _e, _o in seen],
                         ['before_kernel_register_effector_atomic', 'after_kernel_register_effector_atomic',
                          'before_kernel_delete_effector_atomic', 'after_kernel_delete_effector_atomic'])
        self.assertTrue(all(effector == 'decoder_test_packed' and owner == 'demo' for _e, effector, owner in seen))

    async def test_normalize_type_hint_door(self):
        kernel = self.make_kernel()
        self.assertEqual(kernel.multimodal.kernel_normalize_type_hint_atomic('Image/PNG'), 'image_png')
