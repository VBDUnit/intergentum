# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.5 (вердикт 4.5; арх 043 «Универсальность входа»): универсальность входа эффектора — перечисление
`universality` вместо признака «любой»: только объявленные типы / любой бинарный / любой бинарный и текст. Гейты
регистрации, проверка входа и маршрутизатор читают перечисление."""
from kernel.multimodal import (NOT_UNIVERSAL, UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT, UNIVERSALITIES, Analyzer,
                               EffectorExecutionError, EffectorRegistrationError)
from kernel.multimodal.stock import HasContentSession
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase


class UniversalityTest(MultimodalAsyncCase):
    def size(self, name, universality, **kwargs):
        return Analyzer(name=name, session=samples.SizeAnalyzer, universality=universality, max_duration=9.05, **kwargs)

    async def test_three_values_and_the_old_flag_is_gone(self):
        self.assertEqual(UNIVERSALITIES, (NOT_UNIVERSAL, UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT))
        self.assertEqual(self.analyzer().universality, NOT_UNIVERSAL, 'по умолчанию — только объявленные типы')
        with self.assertRaises(TypeError):
            Analyzer(name='analyzer_any_size', session=samples.SizeAnalyzer, universal=True, max_duration=9.05)

    async def test_gates_read_the_enumeration(self):
        kernel = self.make_kernel()
        for bad in (True, 'universal', None):
            with self.subTest(value=bad), self.assertRaises(EffectorRegistrationError):
                self.register(kernel, self.size('analyzer_any_size', bad))
        with self.assertRaises(EffectorRegistrationError):          # не универсальный без типов входа
            self.register(kernel, self.size('analyzer_test_size', NOT_UNIVERSAL))
        for value in (UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT):
            with self.subTest(routable=value), self.assertRaises(EffectorRegistrationError):
                self.register(kernel, self.size('analyzer_any_routed', value, routable=True, lossy=True))

    async def test_binary_universal_takes_any_binary_and_refuses_text(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.size('analyzer_binary_count', UNIVERSAL_BINARY))
        for hint in ('image/png', 'test/raw'):
            chunk = self.hot_chunk(kernel, b'\x19\x92\x09\x05', type_hint=hint)
            self.assertEqual(effector.try_invoke(chunk)[1], {'value': 4})
        with self.assertRaises(EffectorExecutionError):
            effector.try_invoke(self.text('1992'))

    async def test_binary_and_text_universal_takes_both(self):
        kernel = self.make_kernel()

        effector = self.register(kernel, Analyzer(name='analyzer_any_has_it', session=HasContentSession,
                                                  universality=UNIVERSAL_BINARY_AND_TEXT, max_duration=9.05))
        self.assertEqual(effector.try_invoke(self.text('0905'))[1], {'value': True})
        self.assertEqual(effector.try_invoke(self.hot_chunk(kernel, b'\x05', type_hint='image/png'))[1], {'value': True})

    async def test_declared_types_only_when_not_universal(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.analyzer('analyzer_test_size'))
        self.assertEqual(effector.try_invoke(self.hot_chunk(kernel, b'\x09\x05', type_hint='test/raw'))[1], {'value': 2})
        with self.assertRaises(EffectorExecutionError):
            effector.try_invoke(self.hot_chunk(kernel, b'\x09\x05', type_hint='image/png'))

    async def test_stock_analyzers(self):
        kernel = self.make_kernel()
        expected = {'analyzer_any_constant': UNIVERSAL_BINARY_AND_TEXT, 'analyzer_any_has_content': UNIVERSAL_BINARY_AND_TEXT,
                    'analyzer_any_meta_value': UNIVERSAL_BINARY_AND_TEXT, 'analyzer_binary_size': UNIVERSAL_BINARY,
                    'analyzer_binary_head': UNIVERSAL_BINARY, 'analyzer_text_length': NOT_UNIVERSAL}
        for name, value in expected.items():
            with self.subTest(name=name):
                self.assertEqual(kernel.multimodal.kernel_find_effectors_atomic(name)[0].universality, value)
