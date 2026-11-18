# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля изображений на стенде (арх §7): результат — новый чанк в формате входа, отказы по вине вызвавшего —
текстом, вектор — только через растеризацию, множественный результат — по чанку на единицу.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from tests.stand.images._support import ImagesStandCase

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"><rect width="20" height="10" fill="blue"/></svg>'


class ToolsStand(ImagesStandCase):
    async def size_of(self, chunk):
        meta = (await self.image_of(chunk)).frames[0].meta
        return meta.width, meta.height

    async def test_info(self):
        (answer,) = await self.answer('image_info', image=(self.png(40, 30),))
        self.assertIn('40x30', answer.text)
        self.assertIn('PNG', answer.text)

    async def test_resize_keeps_format_and_proportions(self):
        (result,) = await self.answer('image_resize', image=(self.png(40, 20),), size='20x20')
        self.assertIsInstance(result, BinaryChunk)
        self.assertEqual(result.type_hint, 'image/png')
        self.assertEqual(await self.size_of(result), (20, 10))

    async def test_info_and_resize_return_results_in_input_order(self):
        first = self.named('first', self.lib.encode_png(self.frame(40, 20)))
        second = self.named('second', self.lib.encode_png(self.frame(20, 40)))
        (info,) = await self.answer('image_info', image=(first, second))
        rows = info.text.splitlines()
        self.assertTrue(rows[0].startswith('first.png:'))
        self.assertIn('40x20', rows[0])
        self.assertTrue(rows[1].startswith('second.png:'))
        self.assertIn('20x40', rows[1])
        results = await self.answer('image_resize', image=(first, second), size='50%')
        self.assertEqual([result.visible_name for result in results],
                         ['first_resize_1.png', 'second_resize_2.png'])
        self.assertEqual([await self.size_of(result) for result in results], [(20, 10), (10, 20)])

    async def test_bad_batch_has_no_partial_results(self):
        image = self.png()
        wrong = self.chunk(b'not an image', extension='txt')
        for tool, args in (('image_info', {}), ('image_resize', {'size': '50%'})):
            with self.subTest(tool=tool):
                (answer,) = await self.answer(tool, image=(image, wrong), **args)
                self.assertIn(wrong.visible_name, answer.text)
                (answer,) = await self.answer(tool, image=(image,) * 9, **args)
                self.assertIn('1 to 8', answer.text)

    async def test_a_member_out_of_an_archive_opens_by_bytes(self):
        """Вынутое из архива приходит с подсказкой «двоичные данные»: тул ставит подсказку по байтам копией на том же
        блоке (`kernel_copy_chunk_atomic`) — декодер принимает вход по подсказке."""
        member = self.chunk(self.lib.encode_png(self.frame(40, 20)), 'application/octet-stream', 'png')
        (result,) = await self.answer('image_resize', image=(member,), size='20x20')
        self.assertEqual(await self.size_of(result), (20, 10))

    async def test_rotate_by_an_odd_angle_grows_the_canvas(self):
        (result,) = await self.answer('image_rotate', image=(self.png(40, 20),), degrees='30')
        width, height = await self.size_of(result)
        self.assertGreater(height, 20)

    async def test_crop_multi_gives_a_chunk_per_rectangle(self):
        chunks = await self.answer('image_crop_multi', image=(self.png(40, 40),), rects='10x10+0+0; 20x10+5+5@2')
        self.assertEqual(len(chunks), 2)
        self.assertEqual(await self.size_of(chunks[1]), (40, 20))

    async def test_sample_colors_is_honest_about_alpha(self):
        chunk = self.png(4, 4, (255, 0, 0, 128))
        (answer,) = await self.answer('image_sample_colors', image=(chunk,), points='0.5,0.5')
        self.assertEqual(answer.text, '#FF000080')

    async def test_draw_and_text(self):
        (result,) = await self.answer('image_draw_rectangle', image=(self.png(20, 20),), xy='2,2,10,10',
                                      fill='linear:red,blue')
        self.assertEqual(result.type_hint, 'image/png')
        (result,) = await self.answer('image_draw_text', image=(self.png(60, 30),), xy='2,2', text='Hi', bg='white')
        self.assertEqual(await self.size_of(result), (60, 30))

    async def test_watermark_caption_paste(self):
        (result,) = await self.answer('image_watermark', image=(self.png(60, 40),), text='DRAFT', mode='tile')
        self.assertEqual(await self.size_of(result), (60, 40))
        (result,) = await self.answer('image_caption', image=(self.png(60, 40),), text='a caption')
        self.assertGreater((await self.size_of(result))[1], 40)
        (result,) = await self.answer('image_paste', base=(self.png(60, 40),), overlay=(self.png(10, 10),), xy='5,5')
        self.assertEqual(await self.size_of(result), (60, 40))

    async def test_adjust_and_curves(self):
        (result,) = await self.answer('image_adjust_color', image=(self.png(),), brightness='1.2', saturation='0.5')
        self.assertIsInstance(result, BinaryChunk)
        (result,) = await self.answer('image_curves', image=(self.png(),), r='0,0;0.5,0.8;1,1')
        self.assertIsInstance(result, BinaryChunk)

    async def test_animate_and_split(self):
        (animation,) = await self.answer('image_animate', frames=(self.png(), self.png(color=(0, 0, 255, 255))),
                                         direction='pingpong')
        self.assertEqual(animation.type_hint, 'image/apng')
        frames = await self.answer('image_frames', image=(animation,))
        self.assertEqual(len(frames), 2)

    async def test_vector_needs_explicit_rendering(self):
        svg = self.chunk(SVG, 'image/svg+xml', 'svg')
        (answer,) = await self.answer('image_resize', image=(svg,), size='50%')
        self.assertIsInstance(answer, TextChunk)
        self.assertIn('image_render_vector', answer.text)
        (result,) = await self.answer('image_render_svg', image=(svg,), size='40x')
        self.assertEqual(await self.size_of(result), (40, 20))

    async def test_chart_and_diagram(self):
        (chart,) = await self.answer('image_render_chart', spec='type: line\nseries:\n  - name: A\n'
                                                                '    values: [1, 3, 2]\nwidth_px: 300\n')
        self.assertEqual((await self.size_of(chart))[0], 300)
        (diagram,) = await self.answer('image_render_diagram', spec='nodes: [a, b]\nedges:\n  - from: a\n    to: b\n')
        self.assertEqual(diagram.type_hint, 'image/png')

    async def test_refusals_are_text(self):
        (answer,) = await self.answer('image_info', image=(self.chunk(b'plain text here', None, 'txt'),))
        self.assertIn('not an image', answer.text)
        (answer,) = await self.answer('image_crop', image=(self.png(10, 10),), rect='50x50+0+0')
        self.assertIn('does not fit', answer.text)
        (answer,) = await self.answer('image_resize', image=(self.chunk(b'\x89PNG\r\n\x1a\nbroken', None),),
                                      size='50%')
        self.assertIsInstance(answer, TextChunk)

    async def test_limits_and_non_finite_numbers_are_text_refusals(self):
        """Потолки `limits` и особые числа (`nan` проходит сравнения диапазона, `inf` роняет перевод в целое) — отказ
        текстом агенту, а не поломка тела."""
        header_only = self.chunk(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x13\x88\x00\x00\x00\n\x08\x06\x00\x00'
                                 b'\x00\x00\x00\x00\x00', 'image/png', 'png')         # шапка png 5000x10
        cases = (
            ('image_rotate', dict(degrees='nan'), 'finite'),
            ('image_rotate', dict(degrees='inf'), 'finite'),
            ('image_rotate', dict(degrees='361'), '-360..360'),
            ('image_rotate', dict(degrees='30', background='rgb(inf,0,0)'), 'finite'),
            ('image_crop', dict(rect='infx2+0+0'), 'rectangle'),
            ('image_resize', dict(size='inf%'), 'finite'),
            ('image_resize', dict(size='0x6'), 'positive'),
            ('image_resize', dict(size='100000x100000!'), 'result long side'),
            ('image_resize', dict(size='1601%'), '1600'),
            ('image_crop_multi', dict(rects=';'.join(['2x2+0+0'] * 65)), 'rectangles'),
            ('image_crop_multi', dict(rects='2x2+0+0@9'), '0.01..8'),
            ('image_sample_colors', dict(points=';'.join(['0.5,0.5'] * 257)), 'at most 256'),
            ('image_curves', dict(r=';'.join(['0.5,0.5'] * 17)), 'at most 16'),
            ('image_draw_text', dict(xy='2,2', text='x' * 1993), 'at most 1992'),
            ('image_draw_text', dict(xy='nan,2', text='a'), 'finite'),
            ('image_draw_text', dict(xy='2,2', text='a', bg_opacity='nan'), 'finite'),
            ('image_draw_text', dict(xy='2,2', text='a', size='3000'), '4..2048'),
            ('image_draw_line', dict(xy='0,0,5,5,7', width='1'), 'odd'),
            ('image_draw_rectangle', dict(xy='0,0,20000,5', width='1'), 'coordinates'),
            ('image_draw_rectangle', dict(xy='0,0,5,5', width='0'), '0.1..256'),
            ('image_caption', dict(text='x' * 921), 'at most 920'),
            ('image_watermark', dict(text='x' * 206), 'at most 205'),
            ('image_watermark', dict(text='A', wobble='5'), '0..1'),
            ('image_adjust_color', dict(brightness='inf'), 'finite'),
            ('image_adjust_color', dict(saturation='9'), '-1..4'),
        )
        for name, arguments, fragment in cases:
            with self.subTest(tool=name, arguments=str(arguments)[:60]):
                (answer,) = await self.answer(name, image=(self.png(20, 20),), **arguments)
                self.assertIsInstance(answer, TextChunk)
                self.assertIn(fragment, answer.text)
        (answer,) = await self.answer('image_frames', image=(header_only,))
        self.assertIn('long side', answer.text)
        (answer,) = await self.answer('image_animate', frames=(self.png(),), duration='5')
        self.assertIn('10..60000', answer.text)
        (answer,) = await self.answer('image_watermark', image=(self.png(),), mark=(self.png(8, 6),))
        self.assertIn('short side', answer.text)
        (answer,) = await self.answer('image_render_chart', spec='series:\n  - values: [1e400]\n')
        self.assertIn('finite', answer.text)
        (answer,) = await self.answer('image_render_chart', spec='series: [1, 2]\n')
        self.assertIn('mapping', answer.text)
        (answer,) = await self.answer('image_render_diagram', spec='nodes: [a]\nfont_size: 100000\n')
        self.assertIn('font_size', answer.text)
        (answer,) = await self.answer('image_render_diagram', spec='x' * 19921)
        self.assertIn('at most 19920', answer.text)

    # --- письмо головной сессии 02.11: пустой холст, svg текстом, короткое видимое имя результата ---

    def named(self, tail, data=None, hint='image/png', extension='png'):
        """Вложение с собственным хвостом имени (видимое имя `<tail>.<extension>`), как файл с именем; по умолчанию —
        png 8x6."""
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data or self.lib.encode_png(self.frame()), type_hint=hint, extension=extension,
            identifier=new_identifier_with_custom_tail(ChunkId, tail))

    async def pixel(self, chunk, x=0, y=0):
        frame = (await self.image_of(chunk)).frames[0]
        b, g, r, a = frame.data[(y * frame.meta.width + x) * 4:(y * frame.meta.width + x) * 4 + 4]
        return r, g, b, a

    async def test_blank_canvas_of_the_given_size_and_colour(self):
        (canvas,) = await self.answer('image_create_canvas', width='30', height='20', color='red')
        self.assertEqual(canvas.type_hint, 'image/png')
        self.assertEqual(await self.size_of(canvas), (30, 20))
        self.assertEqual(await self.pixel(canvas, 29, 19), (255, 0, 0, 255))
        (clear,) = await self.answer('image_create_canvas', width='4', height='4', color='transparent')
        self.assertEqual((await self.pixel(clear))[3], 0)
        (white,) = await self.answer('image_create_canvas', width='5', height='3')        # умолчание из настроек
        self.assertEqual(await self.pixel(white), (255, 255, 255, 255))
        (drawn,) = await self.answer('image_draw_rectangle', image=(canvas,), xy='2,2,10,10', width='1', fill='blue')
        self.assertEqual(await self.pixel(drawn, 5, 5), (0, 0, 255, 255))

    async def test_blank_canvas_refusals_are_text(self):
        for arguments, fragment in ((dict(width='0', height='5'), '1..8192'),
                                    (dict(width='8193', height='5'), '1..8192'),
                                    (dict(width='1.5', height='5'), 'whole number'),
                                    (dict(width='nan', height='5'), 'finite'),
                                    (dict(width='5', height='5', color='redd'), 'unknown colour')):
            with self.subTest(arguments=arguments):
                (answer,) = await self.answer('image_create_canvas', **arguments)
                self.assertIsInstance(answer, TextChunk)
                self.assertIn(fragment, answer.text)

    async def test_svg_as_text_renders_like_an_attachment(self):
        (result,) = await self.answer('image_render_vector', svg=SVG.decode(), size='40x')
        self.assertEqual(result.type_hint, 'image/png')
        self.assertEqual(await self.size_of(result), (40, 20))
        self.assertEqual(await self.pixel(result, 20, 10), (0, 0, 255, 255))
        (alias,) = await self.answer('image_render_svg', svg='<?xml version="1.0"?>\n' + SVG.decode())
        self.assertEqual(await self.size_of(alias), (20, 10))

    async def test_svg_source_is_exactly_one(self):
        svg = self.chunk(SVG, 'image/svg+xml', 'svg')
        for arguments, fragment in ((dict(image=(svg,), svg=SVG.decode()), 'exactly one source'),
                                    (dict(), 'exactly one source'), (dict(svg='  \n'), 'exactly one source'),
                                    (dict(svg='<html><body/></html>'), 'not svg'),
                                    (dict(svg='<svg>' + 'x' * (256 * 1024)), 'at most 262144')):
            with self.subTest(arguments=str(arguments)[:60]):
                (answer,) = await self.answer('image_render_vector', **arguments)
                self.assertIsInstance(answer, TextChunk)
                self.assertIn(fragment, answer.text)

    async def test_results_get_short_visible_names(self):
        (canvas,) = await self.answer('image_create_canvas', width='4', height='4')
        self.assertEqual(canvas.visible_name, 'canvas.png')
        (chart,) = await self.answer('image_render_chart', spec='series:\n  - values: [1, 2]\n')
        self.assertEqual(chart.visible_name, 'chart.png')
        (svg,) = await self.answer('image_render_vector', svg=SVG.decode())
        self.assertEqual(svg.visible_name, 'svg.png')
        (logo,) = await self.answer('image_render_vector', image=(self.named('logo', SVG, 'image/svg+xml', 'svg'),))
        self.assertEqual(logo.visible_name, 'logo.png')
        (resized,) = await self.answer('image_resize', image=(self.named('ball'),), size='50%')
        self.assertEqual(resized.visible_name, 'ball_resize.png')
        # прошлая операция и приписка ядра ` (2)` в имя следующей не тянутся: цепочка правок имя не растит
        (rotated,) = await self.answer('image_rotate', image=(self.named('ball_resize (2)'),), degrees='90')
        self.assertEqual(rotated.visible_name, 'ball_rotate.png')
        (animation,) = await self.answer('image_animate',
                                         frames=(self.named('ball_frame_1'), self.named('ball_frame_2')))
        self.assertEqual(animation.visible_name, 'ball_animation.png')
        frames = await self.answer('image_frames', image=(animation,))
        self.assertEqual([chunk.visible_name for chunk in frames], ['ball_frame_1.png', 'ball_frame_2.png'])
        (plain,) = await self.answer('image_resize', image=(self.png(),), size='50%')
        self.assertEqual(plain.visible_name, 'resize.png')          # у источника нет имени — только операция
        (answer,) = await self.answer('image_info', image=(self.named('ball'),))
        self.assertIsInstance(answer, TextChunk)                     # текстовые ответы не трогаются
