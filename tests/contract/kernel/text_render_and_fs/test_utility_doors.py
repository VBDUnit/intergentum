# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери утилит ядра для модулей (арх 040 §6.3; ТЗ `kernel_random_base_doors`): генератор случайности ядра и кодеки
base-N. Генератор — тот же процессный, что даёт id и талоны; дверь атомарная и зовётся из синхронного обработчика.
Кодеки — неатомарные двери над `kernel.lib.base_codecs`."""
from kernel.atomic import sync_handler_scope
from kernel.lib.base_codecs import BaseDecodeError
from kernel.modules.context import ModuleContext
from kernel.modules.protocol import ModuleContextProtocol
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase

DOORS = ('kernel_random_bytes_atomic', 'kernel_random_below_atomic', 'kernel_random_float_atomic',
         'kernel_encode_base_non_atomic', 'kernel_decode_base_non_atomic', 'kernel_create_base_encoder_non_atomic',
         'kernel_create_base_decoder_non_atomic')


class RandomDoorsTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def test_types_and_ranges(self):
        data = self.kernel.kernel_random_bytes_atomic(37)
        self.assertIsInstance(data, bytes)
        self.assertEqual(len(data), 37)
        self.assertEqual(self.kernel.kernel_random_bytes_atomic(0), b'')
        draws = [self.kernel.kernel_random_below_atomic(7) for _ in range(500)]
        self.assertTrue(all(0 <= draw < 7 for draw in draws))
        self.assertEqual(set(draws), set(range(7)))                       # 500 бросков: все грани выпадают
        floats = [self.kernel.kernel_random_float_atomic() for _ in range(500)]
        self.assertTrue(all(isinstance(value, float) and 0.0 <= value < 1.0 for value in floats))
        self.assertGreater(len(set(floats)), 490)

    def test_wrong_arguments(self):
        with self.assertRaises(TypeError):
            self.kernel.kernel_random_bytes_atomic('8')
        with self.assertRaises(TypeError):
            self.kernel.kernel_random_below_atomic(True)
        with self.assertRaises(ValueError):
            self.kernel.kernel_random_bytes_atomic(-1)
        with self.assertRaises(ValueError):
            self.kernel.kernel_random_bytes_atomic(65537)
        with self.assertRaises(ValueError):
            self.kernel.kernel_random_below_atomic(0)

    def test_callable_from_a_sync_handler(self):
        # Под флагом синхронного обработчика гейт З-10 пропускает только разрешённое: атомарная дверь — разрешена.
        with sync_handler_scope('probe.on_event'):
            value = self.kernel.kernel_random_float_atomic()
            data = self.kernel.kernel_random_bytes_atomic(4)
        self.assertTrue(0.0 <= value < 1.0)
        self.assertEqual(len(data), 4)


class BaseDoorsTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def test_round_trip_and_stream(self):
        self.assertEqual(self.kernel.kernel_encode_base_non_atomic(b'foobar', 'base64'), 'Zm9vYmFy')
        self.assertEqual(self.kernel.kernel_decode_base_non_atomic('Zm9vYmFy', 'base64'), b'foobar')
        encoder = self.kernel.kernel_create_base_encoder_non_atomic('base32')
        text = encoder.feed(b'foo') + encoder.feed(b'bar') + encoder.finish()
        self.assertEqual(text, 'MZXW6YTBOI======')
        decoder = self.kernel.kernel_create_base_decoder_non_atomic('base32')
        self.assertEqual(decoder.feed(text[:5]) + decoder.feed(text[5:]) + decoder.finish(), b'foobar')

    def test_broken_input_is_a_diagnosed_value_error(self):
        with self.assertRaises(BaseDecodeError) as caught:
            self.kernel.kernel_decode_base_non_atomic('Zm9v$mFy', 'base64')
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual((caught.exception.kind, caught.exception.position), ('alphabet', 4))


class ContextDoorsTest(RenderContractCase):
    def test_modules_have_context_doors_and_protocol_lines(self):
        for name in DOORS:
            self.assertTrue(callable(getattr(ModuleContext, name, None)), name)
            self.assertTrue(hasattr(ModuleContextProtocol, name), name)
