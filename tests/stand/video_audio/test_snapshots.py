# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Exercise the actual media codecs and the runner's output channels."""
import io
import wave
from pathlib import Path

from tests.stand.typhon_heavy._snapshots import SnapshotChecks
from tests.stand.video_audio.test_doors import _VideoFacadeCase, golden


class MediaSnapshots(SnapshotChecks, _VideoFacadeCase):
    async def test_opencv_samples_and_encoded_buffers(self):
        from modules.video_audio.lib import microimg as mi
        for fmt, pixel in [('gray8', b'\x11'), ('gray16', b'\x12\x34'),
                           ('bgr8', b'\xff\0\x01'), ('bgr16', bytes(range(1, 7)))]:
            with self.subTest(fmt=fmt):
                data = pixel * 12
                image = mi.encode_png(mi.make_frame(4, 3, fmt, data))
                chunks = await self.snapshots('OpenCV', f'''import cv2
a = cv2.imdecode({image!r}, cv2.IMREAD_UNCHANGED)
print(a, end="")
publish_result(a.copy(), end="")
a''', returning=True)
                for c in [*chunks, *self.preview]:
                    self.matches(c, self.result.value)
                    self.assertEqual(self.result.value[1:], ('image/png', 'png'))
                    frame = mi.decode(self.payload(c)).frames[0]
                    self.assertEqual((frame.width, frame.height, frame.pixel_format, frame.data),
                                     (4, 3, fmt, data))
        image = mi.encode_png(mi.make_frame(8, 8, 'bgr8', b'\x00\x01\xff' * 64))
        chunks = await self.snapshots('OpenCV', f'''import cv2
a = cv2.imdecode({image!r}, cv2.IMREAD_UNCHANGED)
publish_result(a, end="")
a[0,0] = (255,0,0)
publish_result(a, end="")
for ext in [".jpg", ".gif", ".png"]:
    ok, buf = cv2.imencode(ext, a)
    publish_result(buf, buf.copy(), buf.tobytes(), sep="", end="")
"done"''')
        for c, expected in zip(chunks[:2], [b'\x00\x01\xff', b'\xff\0\0']):
            self.assertEqual(mi.decode(self.payload(c)).frames[0].data[:3], expected)
        self.assertEqual(len(chunks), 11)
        for i, fmt in enumerate(('jpeg', 'gif', 'png')):
            a, b, raw = chunks[2+3*i:5+3*i]
            data = self.payload(raw)
            self.assertEqual(mi.probe(data).source_format, fmt)
            for c in (a, b):
                self.matches(c, (data, 'image/' + fmt, 'jpg' if fmt == 'jpeg' else fmt))

    async def test_av_preserves_position(self):
        from modules.video_audio.lib import microimg as mi
        golden(self.work, 'video.mkv')
        for channel, encoder, mime, ext in [('video', 'to_png', 'image/png', 'png'),
                                             ('audio', 'to_wav', 'audio/wav', 'wav')]:
            with self.subTest(channel=channel):
                script = f'''import av
with av.open("{self.work}/video.mkv") as container:
    n = 0
    for f in container.decode({channel}=0):
        PREVIEW
        publish_result(f.{encoder}(), end="")
        n += 1
        if n == 3:
            break
"done"'''
                control = await self.snapshots('PyAV', script.replace('PREVIEW', 'pass'))
                expected = [self.payload(c) for c in control]
                self.assertEqual(len(expected), 3)
                chunks = await self.snapshots('PyAV', script.replace('PREVIEW',
                    'publish_result(f, end="")'))
                self.assertEqual(len(chunks), 6)
                for i, data in enumerate(expected):
                    self.matches(chunks[i*2], (data, mime, ext))
                    self.assertEqual(self.payload(chunks[i*2+1]), data)
                    if channel == 'video':
                        frame = mi.decode(data).frames[0]
                        self.assertEqual((frame.width, frame.height), (320, 240))
                    else:
                        with wave.open(io.BytesIO(data)) as wav:
                            self.assertGreater(wav.getnframes(), 0)
                            self.assertGreater(wav.getframerate(), 0)

    async def test_pydub_stereo_samples(self):
        pcm = b'\x11\x01\x22\xfe' * 800
        with wave.open(str(Path(self.work) / 'test.wav'), 'wb') as wav:
            wav.setparams((2, 2, 8000, 0, 'NONE', ''))
            wav.writeframes(pcm)
        chunks = await self.snapshots('Pydub', f'''from pydub import AudioSegment
s = AudioSegment.from_file("{self.work}/test.wav")
publish_result(s, s[:1], s.export(format="wav"), sep="", end="")
s''', returning=True)
        self.matches(chunks[0], self.result.value)
        self.assertEqual(self.result.value[1:], ('audio/wav', 'wav'))
        self.assertEqual(self.payload(chunks[0]), self.payload(chunks[2]))
        for c, n in zip(chunks, [800, 8]):
            with wave.open(io.BytesIO(self.payload(c))) as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()), (2, 8000, n))
                self.assertEqual(wav.readframes(n), pcm[:n*4])

    async def test_frame_and_audio_channels(self):
        from modules.video_audio.lib import microimg as mi
        golden(self.work, 'video.mkv')
        for channel, extension in [('video', 'png'), ('audio', 'wav')]:
            await self.routes('PyAV', f'''import av
container = av.open("{self.work}/video.mkv")
for obj in container.decode({channel}=0):
    break''', extension)
        image = mi.encode_png(mi.make_frame(8, 8, 'bgr8', b'\x11\x33\x99' * 64))
        await self.routes('OpenCV', f'import cv2\nobj = cv2.imdecode({image!r}, cv2.IMREAD_UNCHANGED)', 'png')
        with wave.open(str(Path(self.work) / 'short.wav'), 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', ''))
            wav.writeframes(b'\x35\x00' * 32)
        await self.routes('Pydub', f'''from pydub import AudioSegment
obj = AudioSegment.from_file("{self.work}/short.wav")''', 'wav')
