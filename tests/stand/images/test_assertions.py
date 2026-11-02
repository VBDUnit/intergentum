# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения модуля изображений на стенде (арх §11): распознавание по байтам при лживой подсказке, свойства по
шапке синхронно, число кадров асинхронно, комбинатор с вложенным утверждением ядра, прозы на двух языках.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.stand.images._support import ImagesStandCase


class AssertionsStand(ImagesStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    def check(self, spec, argument):
        return self.tree(spec).check(argument, CheckContext(reason_depth=-1, language='en'))

    async def check_async(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_recognition_by_bytes_not_by_hint(self):
        lying = self.chunk(self.lib.encode_png(self.frame()), 'image/bmp', 'bmp')
        self.assertIs(self.check({'assert': 'image.is_png'}, lying), True)
        self.assertIn('not BMP but PNG', str(self.check({'assert': 'image.is_bmp'}, lying)))
        self.assertIs(self.check({'assert': 'image.is_content'}, lying), True)
        self.assertIs(self.check({'assert': 'image.is_raster'}, lying), True)
        text = self.chunk(b'hello world', None, 'txt')
        self.assertIsNot(self.check({'assert': 'image.is_content'}, text), True)

    async def test_vector_and_raw(self):
        svg = self.chunk(b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>', None, 'svg')
        self.assertIs(self.check({'assert': 'image.is_vector'}, svg), True)
        self.assertIs(self.check({'assert': 'image.is_svg'}, svg), True)
        raw_chunk = await self.effector('decoder_image_png').invoke_async(self.png())
        self.assertIs(self.check({'assert': 'image.is_raw'}, raw_chunk), True)
        self.assertIs(self.check({'assert': 'image.width_in_range', 'min': 8, 'max': 8}, raw_chunk), True)

    async def test_properties_from_the_header(self):
        chunk = self.png(40, 30)
        self.assertTrue(self.tree({'assert': 'image.width_in_range', 'min': 10, 'max': 50}).is_sync_allowed)
        self.assertIs(self.check({'assert': 'image.width_in_range', 'min': 10, 'max': 50}, chunk), True)
        self.assertIn('40 px', str(self.check({'assert': 'image.width_in_range', 'max': 20}, chunk)))
        self.assertIs(self.check({'assert': 'image.long_side_in_range', 'min': 40, 'max': 40}, chunk), True)
        self.assertIs(self.check({'assert': 'image.size_multiple_of', 'divisor': 10}, chunk), True)
        self.assertIsNot(self.check({'assert': 'image.width_multiple_of', 'divisor': 16}, chunk), True)
        self.assertIs(self.check({'assert': 'image.colorspace_in', 'set': ['rgba', 'rgb']}, chunk), True)
        self.assertIs(self.check({'assert': 'image.has_alpha'}, chunk), True)

    async def test_frame_count_is_asynchronous(self):
        animation = self.lib.build_animation([self.frame(), self.frame(), self.frame()])
        gif = self.chunk(self.lib.encode_gif(animation), 'image/gif', 'gif')
        spec = {'assert': 'image.frame_count_in_range', 'min': 2, 'max': 5}
        self.assertFalse(self.tree(spec).is_sync_allowed)
        self.assertIs(await self.check_async(spec, gif), True)
        self.assertIsNot(await self.check_async({'assert': 'image.frame_count_in_range', 'max': 1}, gif), True)

    async def test_measure_combinator(self):
        chunk = self.png(40, 30)
        spec = {'assert': 'image.measure', 'measure_name': 'width',
                'inner': {'assert': 'num.in_range', 'min': 30, 'max': 50}}
        self.assertIs(await self.check_async(spec, chunk), True)
        spec['inner'] = {'assert': 'num.in_range', 'min': 1, 'max': 2}
        self.assertIsNot(await self.check_async(spec, chunk), True)

    async def test_prose_on_both_languages(self):
        tree = self.tree({'assert': 'image.width_in_range', 'min': 1, 'max': 2000})
        self.assertEqual(tree.prose('ru'), 'ширина изображения — от 1 до 2000 пикселей')
        self.assertEqual(tree.prose('en'), 'image width is 1–2000 px')

    async def test_measure_reads_on_when_the_header_is_long(self):
        """jpeg с EXIF 10 КиБ перед размерами: синхронные свойства по шапке — ошибка проверки, комбинатор
        `image.measure` дочитывает тело асинхронно (на нём стоят права ролей)."""
        data = self.lib.encode_jpeg(self.frame(40, 30))
        payload = b'Exif\x00\x00' + b'\x00' * 10240
        jpeg = self.chunk(data[:2] + b'\xff\xe1' + (len(payload) + 2).to_bytes(2, 'big') + payload + data[2:],
                          'image/jpeg', 'jpg')
        with self.assertRaises(Exception):
            self.check({'assert': 'image.width_in_range', 'min': 1, 'max': 100}, jpeg)
        spec = {'assert': 'image.measure', 'measure_name': 'height',
                'inner': {'assert': 'num.in_range', 'min': 30, 'max': 30}}
        self.assertIs(await self.check_async(spec, jpeg), True)
        spec['inner'] = {'assert': 'num.in_range', 'min': 1, 'max': 20}
        self.assertIn('30', str(await self.check_async(spec, jpeg)))
