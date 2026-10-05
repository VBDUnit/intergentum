# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.30: стоковые эффекторы регистрирует сам менеджер при старте (владелец — ядро, `routable=false`);
текстовые обработчики — по параметрам, три режима усечения."""
from kernel.multimodal import Analyzer, Processor
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase

STOCK = ('analyzer_any_constant', 'analyzer_any_has_content', 'analyzer_any_meta_value', 'analyzer_text_length',
         'analyzer_text_tokens', 'analyzer_binary_size', 'analyzer_binary_head', 'processor_text_concat',
         'processor_text_truncate', 'processor_text_trim', 'processor_text_split')


class StockEffectorsTest(MultimodalAsyncCase):
    def get(self, kernel, name):
        return kernel.multimodal.kernel_find_effectors_atomic(name)[0]

    async def test_registered_at_start_by_the_kernel(self):
        kernel = self.make_kernel()
        for name in STOCK:
            with self.subTest(name=name):
                effector = self.get(kernel, name)
                self.assertEqual(effector.owner, 'kernel')
                self.assertFalse(effector.routable)
                self.assertTrue(effector.can_run_sync())

    async def test_analyzers(self):
        kernel = self.make_kernel()
        text = self.text('Привет')
        binary = self.hot_chunk(kernel, b'\x01\x02\x03\x04', type_hint='test/raw')
        self.assertEqual(self.get(kernel, 'analyzer_any_constant').try_invoke(binary, {'value': 7})[1], {'value': 7})
        self.assertEqual(self.get(kernel, 'analyzer_any_has_content').try_invoke(text)[1], {'value': True})
        self.assertEqual(self.get(kernel, 'analyzer_any_has_content').try_invoke(self.text(''))[1], {'value': False})
        self.assertEqual(self.get(kernel, 'analyzer_text_length').try_invoke(text)[1], {'value': 6})
        self.assertGreater(self.get(kernel, 'analyzer_text_tokens').try_invoke(text)[1]['value'], 0)
        self.assertEqual(self.get(kernel, 'analyzer_binary_size').try_invoke(binary)[1], {'value': 4})
        self.assertEqual(self.get(kernel, 'analyzer_binary_head').try_invoke(binary, {'count': 2})[1], {'value': b'\x01\x02'})
        self.assertEqual(self.get(kernel, 'analyzer_any_meta_value').try_invoke(self.text('x'), {'key': 'absent_key'})[1],
                         {'value': None})

    async def test_text_processors(self):
        kernel = self.make_kernel()
        concat = self.get(kernel, 'processor_text_concat')
        self.assertEqual(concat.try_invoke([self.text('a'), self.text('b')], {'separator': '-'})[1].text, 'a-b')
        truncate = self.get(kernel, 'processor_text_truncate')
        source = [self.text('0123456789')]
        self.assertEqual(truncate.try_invoke(source, {'percent': 50, 'mode': 'middle', 'placeholder': '…'})[1].text, '01…789')
        self.assertEqual(truncate.try_invoke(source, {'percent': 40, 'mode': 'start', 'placeholder': ''})[1].text, '456789')
        self.assertEqual(truncate.try_invoke(source, {'percent': 40, 'mode': 'end', 'placeholder': '#'})[1].text, '012345#')
        self.assertEqual(truncate.try_invoke(source, {'percent': 40, 'mode': 'middle', 'placeholder': '#'})[1].text, '012#789')
        trim = self.get(kernel, 'processor_text_trim')
        self.assertEqual(trim.try_invoke(self.text('0123456789'), {'max_chars': 5, 'mode': 'middle', 'placeholder': '~'})[1].text,
                         '01~89')
        self.assertEqual(trim.try_invoke(self.text('abc'), {'max_chars': 5, 'mode': 'end', 'placeholder': '~'})[1].text, 'abc')
        split = self.get(kernel, 'processor_text_split')
        self.assertEqual([c.text for c in split.try_invoke(self.text('abcdefg'), {'max_chars': 3})[1]], ['abc', 'def', 'g'])
