# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пары конвертера (концепт 043 «Словарь-список возможных конвертаций»; решение владельца 28.10): словарь или
последовательность пар; у немаршрутизируемого один вход даёт несколько выходов (разбор контейнера), у
маршрутизируемого — у входа один выход (гейт), потому что маршрутизатор не говорит звену, какой выход нужен."""
from kernel.multimodal import Converter, EffectorExecutionError, EffectorRegistrationError, Field
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase

BOX = (('test/box', 'text/markdown'), ('test/box', 'test/png'), ('test/box', 'test/jpeg'))


class ConverterPairsTest(MultimodalAsyncCase):
    def unpack(self, name='converter_test_box_extract', pairs=BOX, **kwargs):
        return Converter(name=name, session=samples.Unpack, pairs=pairs, max_duration=9.05,
                         parameters=(Field('kind', 'str', default='test/png'),), **kwargs)

    async def test_one_input_gives_several_declared_outputs(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.unpack())
        self.assertEqual(effector.pairs, BOX)
        self.assertEqual(effector.input_types, ('test/box',))
        self.assertEqual(effector.output_types, ('text/markdown', 'test/png', 'test/jpeg'))
        for kind in ('test/png', 'test/jpeg'):
            ok, made = effector.try_invoke(self.text('содержимое', 'test/box'), {'kind': kind})
            self.assertTrue(ok)
            self.assertEqual([chunk.type_hint for chunk in made], ['text/markdown', kind])

    async def test_undeclared_output_is_still_refused(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.unpack())
        with self.assertRaises(EffectorExecutionError):
            effector.try_invoke(self.text('содержимое', 'test/box'), {'kind': 'test/gif'})

    async def test_routable_converter_keeps_one_output_per_input(self):
        kernel = self.make_kernel()
        with self.assertRaises(EffectorRegistrationError):
            self.register(kernel, self.unpack(routable=True, lossy=False))
        single = self.register(kernel, self.unpack('converter_test_box_to_markdown', pairs=BOX[:1], routable=True,
                                                   lossy=False))
        self.assertEqual(single.pairs, BOX[:1])
        route = kernel.multimodal.kernel_find_route_non_atomic('test/box', 'text/markdown')
        self.assertEqual(tuple(route.names), ('converter_test_box_to_markdown',))

    async def test_dictionary_form_and_repeated_pairs(self):
        kernel = self.make_kernel()
        effector = self.register(kernel, self.unpack('converter_test_dict', pairs={'test/a': 'test/b', 'Test/C': 'test/b'}))
        self.assertEqual(effector.pairs, (('test/a', 'test/b'), ('test/c', 'test/b')))
        twice = self.unpack('converter_test_twice', pairs=(BOX[0], BOX[0]))
        self.assertEqual(twice.pairs, BOX[:1])
        with self.assertRaises(TypeError):
            self.unpack('converter_test_bad', pairs=(('test/a',),))
