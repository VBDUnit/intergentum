# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Универсальный конвертер (арх 043, v26.142; решение владельца 29.10): вход любой по универсальности, поэтому пар
«тип входа → тип выхода» нет — только типы выхода `output_types` (LLM-конвертер «любой контент → текст»). Пары у
универсального, голые типы выхода у обычного, универсальный без типов выхода, маршрутизируемый универсальный — отказ
гейта. Результат сверяется с объявленными типами выхода, как у всех."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import (UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT, Converter, EffectorExecutionError,
                               EffectorRegistrationError, Field, SingleShotSession)
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase


class Describe(SingleShotSession):
    """Любой чанк → текст «вид:подсказка» с подсказкой типа из параметра `to`."""

    def process(self, input, parameters):
        kind = 'text' if hasattr(input, 'text') else 'binary'
        return TextChunk(f'{kind}:{input.type_hint}', type_hint=parameters['to'])


class UniversalConverterTest(MultimodalAsyncCase):
    def retype(self, name='converter_any_test', to='text/plain', **kwargs):
        passport = dict(universality=UNIVERSAL_BINARY_AND_TEXT, output_types=('text/plain',))
        passport.update(kwargs)
        return Converter(name=name, session=Describe, max_duration=9.05,
                         parameters=(Field('to', 'str', default=to),), **passport)

    async def test_any_input_gives_a_declared_output(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.retype())
        self.assertEqual(effector.pairs, ())
        self.assertEqual(effector.input_types, ())
        self.assertEqual(effector.output_types, ('text/plain',))
        binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01', type_hint='test/blob')
        for source in (self.text('слово', 'text/markdown'), binary):
            ok, made = effector.try_invoke(source, {})
            self.assertTrue(ok)
            self.assertEqual(made.type_hint, 'text/plain')

    async def test_undeclared_output_is_refused(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.retype())
        with self.assertRaises(EffectorExecutionError):
            effector.try_invoke(self.text('слово'), {'to': 'test/other'})

    async def test_universal_binary_takes_any_binary_but_not_undeclared_text(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.retype('converter_binary_test', universality=UNIVERSAL_BINARY))
        binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00', type_hint='test/blob')
        ok, made = effector.try_invoke(binary, {})
        self.assertTrue(ok)
        self.assertEqual(made.type_hint, 'text/plain')
        with self.assertRaises(EffectorExecutionError):
            effector.try_invoke(self.text('слово'), {})

    async def test_gate_refusals(self):
        kernel = self.make_kernel()
        refused = {
            'пары у универсального': self.retype('converter_test_a', pairs={'test/a': 'text/plain'}),
            'пары и типы у универсального': self.retype('converter_test_b', pairs={'test/a': 'text/plain'},
                                                        output_types=('text/plain',)),
            'универсальный без типов выхода': self.retype('converter_test_c', output_types=()),
            'маршрутизируемый универсальный': self.retype('converter_test_d', routable=True, lossy=False),
            'голые типы у обычного': Converter(name='converter_test_e', session=Describe, max_duration=9.05,
                                               pairs={'test/a': 'test/b'}, output_types=('test/c',)),
            'обычный только с типами выхода': Converter(name='converter_test_f', session=Describe,
                                                        max_duration=9.05, output_types=('test/c',)),
        }
        for case, effector in refused.items():
            with self.subTest(case=case), self.assertRaises(EffectorRegistrationError):
                self.register(kernel, effector)
        self.assertFalse(any(kernel.multimodal.kernel_effector_exists_atomic(effector.name)
                             for effector in refused.values()))
