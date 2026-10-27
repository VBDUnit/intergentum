# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Golden-набор форматов на стенде (навык content-modules §10): каждый формат, который модуль читает, узнаётся по
байтам при ложной и пустой подсказке, ядро определяет его тип, токены считаются по заголовку, свой декодер
разворачивает его в сырьё с геометрией в мете, `image_info` о нём рассказывает. Вектор декодируется только явно.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests._support.waiting import within
from tests.stand.images import golden
from tests.stand.images._support import ImagesStandCase

#: Утверждение формата по имени формата (у ico — `is_ico`, подсказка `image/x-icon`).
ASSERTION = {name: f'image.is_{name}' for name in golden.HANDMADE}
#: Чем лгать в подсказке: заведомо другой формат.
LIE = 'image/gif'


class FormatsStand(ImagesStandCase):
    def files(self):
        """Формат → (байты, подсказка, расширение): ручные сборщики плюс то, что пишет сама библиотека."""
        out = {name: (build(), hint, extension) for name, (build, hint, extension) in golden.HANDMADE.items()}
        frame = self.frame(golden.WIDTH, golden.HEIGHT, golden.RGB + (255,))
        animation = self.lib.build_animation([frame, self.frame(golden.WIDTH, golden.HEIGHT, (0, 0, 255, 255))])
        out['png'] = (self.lib.encode_png(frame), 'image/png', 'png')
        out['jpeg'] = (self.lib.encode_jpeg(frame), 'image/jpeg', 'jpg')
        out['gif'] = (self.lib.encode_gif(animation), 'image/gif', 'gif')
        out['apng'] = (self.lib.encode_png(animation), 'image/apng', 'png')
        return out

    def check(self, name, chunk):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': name}, format='structure',
                                                                        strict=True)
        return tree.check(chunk, CheckContext(reason_depth=-1, language='en'))

    async def test_every_format_is_recognized_by_bytes(self):
        for name, (data, hint, extension) in self.files().items():
            for given in (LIE if hint != LIE else 'image/png', None):
                with self.subTest(format=name, hint=given):
                    chunk = self.chunk(data, given, extension)
                    self.assertIs(self.check(f'image.is_{name}', chunk), True)
                    self.assertIs(self.check('image.is_content', chunk), True)
                    vector = name in golden.VECTOR
                    self.assertIs(self.check('image.is_vector' if vector else 'image.is_raster', chunk), True)
                    detection = self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic(chunk)
                    self.assertEqual(detection.content_type, hint)

    async def test_tokens_come_from_the_header(self):
        for name, (data, hint, extension) in self.files().items():
            with self.subTest(format=name):
                chunk = self.chunk(data, hint, extension)
                self.assertGreater(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(chunk), 0)

    async def test_every_raster_format_decodes_with_its_decoder(self):
        for name, (data, hint, extension) in self.files().items():
            if name in golden.VECTOR:
                continue
            with self.subTest(format=name):
                raw_chunk = await within(self.effector(f'decoder_image_{name}').invoke_async(
                    self.chunk(data, hint, extension)))
                info = self.raw.info(raw_chunk)
                self.assertEqual((info['width_px'], info['height_px']), (golden.WIDTH, golden.HEIGHT))
                if name not in ('jpeg', 'xbm', 'gif', 'apng'):     # jpeg — с потерями; xbm — двухцветный
                    pixel = bytes(await raw_chunk.read_async(0, 3))
                    r, g, b = golden.RGB
                    self.assertEqual(pixel, bytes((b, g, r)))

    async def test_vector_decodes_only_explicitly(self):
        for name in golden.VECTOR:
            build, hint, extension = golden.HANDMADE[name]
            with self.subTest(format=name):
                self.assertFalse(self.effector(f'decoder_image_{name}').routable)
                raw_chunk = await within(self.effector(f'decoder_image_{name}').invoke_async(
                    self.chunk(build(), hint, extension)))
                self.assertEqual(raw_chunk.type_hint, 'image/bgra8')

    async def test_info_tool_tells_about_every_format(self):
        for name, (data, hint, extension) in self.files().items():
            with self.subTest(format=name):
                text = ''.join(chunk.text for chunk in await self.answer(
                    'image_info', image=(self.chunk(data, hint, extension),)) if hasattr(chunk, 'text'))
                self.assertIn(f'{golden.WIDTH if name != "emf" else ""}', text)
                self.assertNotIn('not an image', text.lower())
