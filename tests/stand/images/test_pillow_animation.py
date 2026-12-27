# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кадры Pillow в реальном воркере. Контейнеры проверяет получатель вне фасада."""
import importlib
import struct
import unittest
import zlib

from kernel.entities.chunks import BinaryChunk
from tests._support.frames import as_module
from tests.stand.typhon_heavy._support import HAS_IMAGES, HeavyStandCase


PAIR = '''
from PIL import Image, ImageSequence, ImageDraw

def colors(im):
    return [f.getpixel((0, 0))[:3] for f in ImageSequence.frames(im)]

def iterate(im):
    return [f.getpixel((0, 0))[:3] for f in ImageSequence.Iterator(im)]

a = Image.new("RGB", (2, 2), "red")
b = Image.new("RGB", (2, 2), "blue")
im = ImageSequence.build([a, b], duration=100, loop=3)
im.seek(1)
'''
DRAW = 'ImageDraw.Draw(im).rectangle((0, 0, 1, 1), fill="green")\n'
RED = (255, 0, 0)
GREEN = (0, 128, 0)
BLUE = (0, 0, 255)


def png_control(data):
    """Проверить структуру чанков PNG, включая место acTL и число fcTL."""
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise AssertionError('PNG signature')
    offset = 8
    types = []
    control = None
    while offset < len(data):
        if len(data) - offset < 12:
            raise AssertionError('short PNG chunk')
        n, kind = struct.unpack_from('>I4s', data, offset)
        end = offset + 8 + n
        if end + 4 > len(data) or zlib.crc32(data[offset + 4:end]) != struct.unpack_from('>I', data, end)[0]:
            raise AssertionError('invalid PNG length or CRC')
        if kind == b'acTL':
            if control is not None or b'IDAT' in types or b'fcTL' in types or n != 8:
                raise AssertionError('duplicate, late or truncated acTL')
            control = struct.unpack_from('>II', data, offset + 8)
        types.append(kind)
        offset = end + 4
    if types[:1] != [b'IHDR'] or b'IDAT' not in types or types.index(b'IEND') != len(types) - 1:
        raise AssertionError('PNG chunk order')
    if types.count(b'fcTL') != (control[0] if control else 0):
        raise AssertionError('wrong frame count')
    return control


def partial_apng():
    """Два пикселя. Наложение полупрозрачного синего на красный и откат PREVIOUS."""
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))

    def control(index, width, left, dispose, blend):
        return chunk(b'fcTL', struct.pack('>IIIIIHHBB', index, width, 1, left, 0, 1, 10, dispose, blend))

    def scanline(*rgba):
        return zlib.compress(bytes([0, *rgba]))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 1, 8, 6, 0, 0, 0))
            + chunk(b'acTL', struct.pack('>II', 3, 5))
            + control(0, 2, 0, 0, 0) + chunk(b'IDAT', scanline(*RED, 255, *RED, 255))
            + control(1, 1, 0, 2, 1) + chunk(b'fdAT', struct.pack('>I', 2) + scanline(*BLUE, 128))
            + control(3, 1, 1, 0, 0) + chunk(b'fdAT', struct.pack('>I', 4) + scanline(*GREEN, 255))
            + chunk(b'IEND', b''))


@unittest.skipUnless(HAS_IMAGES, 'модуля изображений нет')
class PillowAnimationTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.catalog_ready()
        self.mi = importlib.import_module('modules.images.lib.microimg')

    async def execute(self, script, **kwargs):
        messages, answer = await self.call(script=script + '\n"ok"', packages='Pillow', **kwargs)
        self.assertEqual(self.script_output(answer, 'value'), ['ok'], self.text_of(answer))
        return [bytes(c.try_read(0, c.size)) for m in messages if self.meta_of(m, 'forward_group')
                for c in m.chunks if isinstance(c, BinaryChunk)]

    def check_frames(self, data, colors, delays, loop):
        animation = self.mi.decode(data)
        self.assertEqual(animation.meta.loop_count, loop)
        self.assertEqual([f.duration_ms for f in animation.frames], delays)
        self.assertEqual(len(animation.frames), len(colors))
        for frame, rgb in zip(animation.frames, colors):
            self.assertEqual((frame.width, frame.height), (2, 2))
            r, g, b = rgb
            self.assertEqual(self.mi.convert(frame, 'bgra8').data, bytes((b, g, r, 255)) * 4)

    async def test_traversal_from_zero_with_live_second_frame(self):
        await self.execute(PAIR + f'''
assert colors(im) == {[RED, BLUE]!r}
assert iterate(im) == colors(im)
{DRAW}
assert im.getpixel((0, 0)) == {GREEN!r}
assert colors(im) == {[RED, GREEN]!r}
assert iterate(im) == colors(im)
assert im.tell() == 1
''')

    async def test_seek_keeps_edits(self):
        await self.execute(PAIR + DRAW + f'''
im.seek(1)
im.seek(0)
assert im.getpixel((0, 0)) == {RED!r}
im.seek(1)
assert im.getpixel((0, 0)) == {GREEN!r}
''')

    async def test_total_includes_first_frame(self):
        await self.execute(PAIR + '''
assert a.total_duration == 0
assert im.total_duration == 200
a.append_frame(b, duration=75)
assert a.total_duration == 150
''')

    async def test_encode_current_and_reopen(self):
        png, gif = await self.execute(PAIR + DRAW + '''
publish_result(im.to_png(), im.to_gif(), sep="", end="")
assert im.tell() == 1
''')
        for data in (png, gif):
            self.check_frames(data, [RED, GREEN], [100, 100], 3)
        await self.execute(PAIR + DRAW + f'''
for data in [im.to_png(), im.to_gif()]:
    restored = Image.open(data)
    assert colors(restored) == {[RED, GREEN]!r}
    assert iterate(restored) == colors(restored)
    assert restored.total_duration == 200
''')

    async def test_reopen_preserves_loop(self):
        first, second = await self.execute(PAIR + '''
first = im.to_png()
publish_result(first, Image.open(first).to_png(), sep="", end="")
''')
        for data in (first, second):
            self.assertEqual(png_control(data), (2, 3))
            self.check_frames(data, [RED, BLUE], [100, 100], 3)

    async def test_three_slots_held_references_iterators_and_close(self):
        await self.execute(PAIR + '''
white = Image.new("RGB", (2, 2), "white")
im.append_frame(white, duration=40)
assert im.tell() == 1 and im.total_duration == 240
px = im.load()
draw = ImageDraw.Draw(im)
im.seek(2)
px[0, 0] = (1, 2, 3)
im.seek(0)
draw.rectangle((0, 0, 1, 1), fill="green")
im.seek(1)
im.paste(a, (0, 0))
im.putpixel((1, 1), (10, 20, 30))
im.seek(2)
assert px[0, 0] == (1, 2, 3)
assert im.tell() == 2
expect = [bytes([0,128,0])*4, bytes([255,0,0])*3 + bytes([10,20,30]), bytes([1,2,3]) + bytes([255])*9]
it = ImageSequence.Iterator(im)
other = ImageSequence.Iterator(im)
assert it[0].tobytes() == expect[0] and it[2].tobytes() == expect[2]
assert [f.tobytes() for f in it] == expect
assert [f.tobytes() for f in other] == expect
frames = ImageSequence.frames(im)
copy = im.copy()
copy.thumbnail((1,1))
assert copy.size == (1,1) and copy.n_frames == 1
frames[0].putpixel((0,0), (0,0,0))
assert [f.tobytes() for f in ImageSequence.frames(im)] == expect
assert im.tell() == 2
im.putpixel((0,0), (4,5,6))
im.close()
assert frames[2].tobytes() == expect[2] and frames[1].tobytes() == expect[1]
try:
    px[0, 0]
    assert False
except ValueError:
    pass
try:
    it[0]
    assert False
except ValueError:
    pass
''')

    async def test_refusals_do_not_change_position_or_pixels(self):
        await self.execute(PAIR + DRAW + '''
before = im.to_png()
it = ImageSequence.Iterator(im)
for bad in [-1, 2, 10]:
    try:
        im.seek(bad)
        assert False
    except ValueError:
        pass
    try:
        it[bad]
        assert False
    except ValueError:
        pass
try:
    im.thumbnail((1, 1))
    assert False
except ValueError:
    pass
im.thumbnail((4, 4))
for bad in [Image.new("L", (2,2)), Image.new("RGB", (1,2))]:
    try:
        im.append_frame(bad)
        assert False
    except ValueError:
        pass
assert im.tell() == 1 and im.to_png() == before and im.total_duration == 200
''')

    async def test_color_scope_uses_live_frame_without_moving(self):
        await self.execute(PAIR + '''
ImageDraw.Draw(im).rectangle((0, 0, 1, 1), fill="white")
for index, expected in [(0, 0), (1, 4)]:
    plot, report = im.color_scope("histogram-r", frame=index, sampling="full")
    assert report["levels"]["Y"]["at_255"] == expected
    plot.close()
assert im.tell() == 1
''')

    async def test_pingpong_and_independent_reverse_frame(self):
        before, after = await self.execute(PAIR + '''
c = Image.new("RGB", (2,2), "green")
im = ImageSequence.build([a, b, c], duration=50, direction="pingpong", loop=5)
im.seek(1)
before = im.to_png()
im.paste(a, (0,0))
im.seek(3)
assert im.getpixel((0,0)) == (0,0,255)
publish_result(before, Image.open(im.to_png()).to_png(), sep="", end="")
''')
        self.check_frames(before, [RED, BLUE, GREEN, BLUE], [50]*4, 5)
        self.check_frames(after, [RED, RED, GREEN, BLUE], [50]*4, 5)

    async def test_save_all_and_one_time_overrides(self):
        png, gif, again = await self.execute(PAIR + DRAW + f'''
root = "{self.work.replace(chr(92), '/')}/"
im.save(root+"one.png")
im.save(root+"one.gif", save_all=False)
im.save(root+"all.png", save_all=True)
im.save(root+"all.gif", save_all=True)
for ext in ["png", "gif"]:
    im.save(root+"more."+ext, save_all=True, duration=[14, 25, 30], append_images=[b], loop=0)
im.save(root+"delay.png", save_all=True, duration=60)
assert im.tell() == 1 and im.n_frames == 2 and im.total_duration == 200
loaded = Image.open(root+"more.png")
loaded.seek(2)
ImageDraw.Draw(loaded).rectangle((0,0,1,1), fill="red")
assert loaded.total_duration == 69
publish_result(im.to_png(), im.to_gif(), loaded.to_png(), sep="", end="")
''', paths=f'{self.work} rw')
        self.assertEqual(png_control(self.read('all.png')), (2, 3))
        self.assertIsNone(png_control(self.read('one.png')))
        for ext, data in [('png', png), ('gif', gif)]:
            self.assertEqual(self.read('all.' + ext), data)
            self.check_frames(data, [RED, GREEN], [100, 100], 3)
            single = self.mi.decode(self.read('one.' + ext)).frames
            self.assertEqual(len(single), 1)
            self.assertEqual(self.mi.convert(single[0], 'bgr8').data, bytes(GREEN)*4)
        self.check_frames(self.read('more.png'), [RED, GREEN, BLUE], [14, 25, 30], 0)
        self.check_frames(self.read('more.gif'), [RED, GREEN, BLUE], [10, 30, 30], 0)
        self.check_frames(self.read('delay.png'), [RED, GREEN], [60, 60], 3)
        self.check_frames(again, [RED, GREEN, RED], [14, 25, 30], 0)

    async def test_transparency_grey_and_wide_png(self):
        for fmt, pixels in [('gray8', b'\x08\x80\xff\0'), ('gray16', struct.pack('<4H', 0, 256, 511, 65535)),
                            ('bgra8', bytes((90, 50, 64, 128, 1, 2, 3, 0, 89, 15, 5, 255, 0, 0, 0, 64)))]:
            with self.subTest(fmt=fmt):
                source = self.mi.build_animation([
                    self.mi.make_frame(2, 2, fmt, p, duration_ms=d)
                    for p, d in [(pixels, 50), (pixels[::-1], 120)]], loop_count=2)
                self.put('test.png', self.mi.encode_png(source))
                data, = await self.execute(f'''
from PIL import Image, ImageSequence
im = Image.open("{self.work.replace(chr(92), '/')}/test.png")
im.seek(1)
assert im.copy().tobytes() == im.tobytes()
im.seek(0)
assert im.total_duration == 170
publish_result(im.to_png(), end="")
''', paths=f'{self.work} r')
                restored = self.mi.decode(data)
                self.assertEqual([self.mi.convert(f, fmt).data for f in restored.frames], [pixels, pixels[::-1]])

    async def test_decoded_frames_are_composited_exactly_once(self):
        self.put('partial.png', partial_apng())
        first, second = await self.execute(f'''
from PIL import Image
im = Image.open("{self.work.replace(chr(92), '/')}/partial.png")
im.seek(1)
first = im.to_png()
im.putpixel((1, 0), (0, 0, 255, 255))
im.seek(2)
publish_result(first, im.to_png(), sep="", end="")
''', paths=f'{self.work} r')
        red, blue, green = (bytes((*rgb[::-1], 255)) for rgb in (RED, BLUE, GREEN))
        purple = bytes((128, 0, 127, 255))
        for data, right in [(first, red), (second, blue)]:
            self.assertEqual(png_control(data), (3, 5))
            self.assertEqual([f.data for f in self.mi.decode(data).frames],
                             [red * 2, purple + right, red + green])

    async def program(self, script, **options):
        lib = importlib.import_module('modules.typhon_heavy.lib.typhon_heavy')
        package = (await self.catalog_ready()).find('Pillow')
        values = [lib.create(name, as_=alias, facade=package.name) for alias, name in package.entries]
        with as_module('typhon_heavy'):
            return await lib.run_async(script, values=values, serotonin=self.module_state.SETTINGS.limits.serotonin,
                                       facade_module=[package.path], **options)

    async def test_budget_interruptions_and_recovery_in_the_same_pool(self):
        base = '''from PIL import Image
im = Image.new("RGB", (256, 256), "red")
im.append_frame(im)
print("ready")
'''
        for step, cap in [('im.append_frame(im)', 500000), ('im.seek(1)', 650000), ('im.to_png()', 1000000)]:
            with self.subTest(step=step):
                result = await self.program(base + step, cortisol_cap=cap)
                self.assertFalse(result.ok)
                self.assertEqual(result.error.kind, 'burnout', result.error)
                self.assertIn('ready', ''.join(result.output))
                next_run = await self.program(PAIR + DRAW + 'im', cortisol_cap=cap)
                self.assertTrue(next_run.ok, next_run.error)
                self.check_frames(next_run.value[0], [RED, GREEN], [100, 100], 3)

    async def test_nested_values_and_programmatic_results(self):
        for expression in ['exit(im)', 'im', '[im, im]']:
            with self.subTest(expression=expression):
                result = await self.program(PAIR + DRAW + expression)
                self.assertTrue(result.ok, result.error)
                items = result.value if expression.startswith('[') else [result.value]
                self.assertEqual(len(items), 2 if expression.startswith('[') else 1)
                for data, mime, ext in items:
                    self.assertEqual((mime, ext), ('image/apng', 'png'))
                    self.assertEqual(png_control(data), (2, 3))
                    self.check_frames(data, [RED, GREEN], [100, 100], 3)

    async def test_preview_and_independent_snapshots(self):
        messages, answer = await self.call(packages='Pillow', script=PAIR + DRAW + '''
print(im)
publish_result(im, im.copy(), end="")
im.paste(a, (0,0))
publish_result(im, im, sep="", end="")
assert im.tell() == 1
im.close()
"ok"''')
        self.assertEqual(self.script_output(answer, 'value'), ['ok'], self.text_of(answer))
        preview, = [c for c in self.local_prints(messages) if isinstance(c, BinaryChunk)]
        results = [c for m in messages if self.meta_of(m, 'forward_group')
                   for c in m.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(len({c.id for c in [preview, *results]}), 5)
        for chunk, color in zip([preview, *results], [GREEN, GREEN, None, RED, RED]):
            data = bytes(chunk.try_read(0, chunk.size))
            if color is None:
                self.assertEqual((chunk.type_hint, chunk.extension), ('image/png', 'png'))
                self.assertIsNone(png_control(data))
                self.assertEqual(self.mi.decode(data, want_format='bgr8').frames[0].data, bytes(GREEN)*4)
            else:
                self.assertEqual((chunk.type_hint, chunk.extension), ('image/apng', 'png'))
                self.assertEqual(png_control(data), (2, 3))
                self.check_frames(data, [RED, color], [100, 100], 3)

    async def test_text_containers_and_refusal_among_successes(self):
        messages, answer = await self.call(packages='Pillow; FileProbe', script=PAIR + '''
print(str(im), f"{im}", [im], (b"png", "image/png", "png"))
stamp.as_mode("refuse")
publish_result(im, stamp, im.copy(), sep="", end="")
"done"''')
        self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer))
        self.assertFalse(any(isinstance(c, BinaryChunk) for c in self.local_prints(messages)))
        self.assertIn('image/png', self.local_text(messages))
        first, error, last = [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        self.assertIn('Export error (argument 2, Image)', error.text)
        self.assertEqual((first.type_hint, last.type_hint), ('image/apng', 'image/png'))

    async def test_closed_object_never_publishes_a_file(self):
        messages, answer = await self.call(packages='Pillow', script=PAIR + '''
im.close()
publish_result(im, end="")
''')
        self.assertFalse(any(isinstance(c, BinaryChunk) for m in messages for c in m.chunks))
        self.assertRegex(self.text_of(answer).lower(), 'closed|stale reference')

    async def test_edited_jpeg_publishes_png_and_explicit_file_stays_jpeg(self):
        path = self.work.replace(chr(92), '/') + '/still.jpg'
        messages, answer = await self.call(packages='Pillow', paths=f'{self.work} rw', script=PAIR + f'''
a.save("{path}")
photo = Image.open("{path}")
photo.putpixel((0,0), (12,34,56))
publish_result(photo, end="")
publish_result(file="{path}")
"ok"''')
        self.assertEqual(self.script_output(answer, 'value'), ['ok'], self.text_of(answer))
        first, last = [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        self.assertEqual((first.type_hint, first.extension), ('image/png', 'png'))
        data = bytes(first.try_read(0, first.size))
        self.assertIsNone(png_control(data))
        self.assertEqual(self.mi.decode(data, want_format='bgr8').frames[0].data[:3], bytes([56, 34, 12]))
        self.assertEqual(last.extension, 'jpg')
        self.assertEqual(bytes(last.try_read(0, last.size)), self.read('still.jpg'))

    async def test_help_reaches_the_tool(self):
        for kwargs in [{}, {'section': 'animation'}]:
            _, answer = await self.call('describe_package', package='Pillow', **kwargs)
            for example in ('print(im)', 'publish_result(im)', 'publish_result(im.copy())', 'save_all=True'):
                self.assertIn(example, self.text_of(answer))

    async def test_unrepresentable_apng_delay_is_a_local_refusal(self):
        messages, answer = await self.call(packages='Pillow', script=PAIR + '''
for delay in [0, 65536]:
    long = ImageSequence.build([a, b], duration=delay)
    long.seek(1)
    publish_result(a, long, b, sep="", end="")
    assert long.tell() == 1
    assert long.total_duration == 2 * delay
"ok"''')
        self.assertEqual(self.script_output(answer, 'value'), ['ok'], self.text_of(answer))
        items = [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        self.assertEqual(len(items), 6)
        for start in (0, 3):
            before, error, after = items[start:start + 3]
            self.assertEqual((before.type_hint, after.type_hint), ('image/png', 'image/png'))
            self.assertIn('Export error (argument 2, Image)', error.text)
            self.assertIn('duration=100', error.text)

    async def test_zero_loop_and_delay_and_finite_gif_round_trip(self):
        gif, again = await self.execute(PAIR + f'''
root = "{self.work.replace(chr(92), '/')}/"
im.save(root+"zero.gif", save_all=True, duration=0, loop=0)
im.save(root+"zero.png", save_all=True, loop=0)
gif = im.to_gif()
restored = Image.open(gif)
restored.seek(1)
publish_result(gif, restored.to_gif(), sep="", end="")
assert im.tell() == 1 and im.total_duration == 200 and restored.tell() == 1
''', paths=f'{self.work} rw')
        self.check_frames(self.read('zero.gif'), [RED, BLUE], [0, 0], 0)
        self.check_frames(self.read('zero.png'), [RED, BLUE], [100, 100], 0)
        for data in (gif, again):
            self.check_frames(data, [RED, BLUE], [100, 100], 3)

    async def test_gif_without_first_delay_counts_only_known_time(self):
        # GIF 1×1 без Graphics Control Extension перед первым кадром, второй — 5 сотых.
        header = b'GIF89a\x01\0\x01\0\x80\0\0\0\0\0\xff\xff\xff'
        frame = b',\0\0\0\0\x01\0\x01\0\0\x02\x02\x44\x01\0'
        self.put('missing.gif', header + frame + b'!\xf9\x04\x00\x05\0\0\0' + frame + b';')
        data, = await self.execute(f'''
from PIL import Image
im = Image.open("{self.work.replace(chr(92), '/')}/missing.gif")
assert im.total_duration == 50
im.seek(1)
publish_result(im.to_png(), end="")
assert im.tell() == 1 and im.total_duration == 50
''', paths=f'{self.work} r')
        self.assertEqual([f.duration_ms for f in self.mi.decode(data).frames], [100, 50])
