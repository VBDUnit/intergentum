# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Build the audio-reading atlas through the production window and render effectors.

Run from the repository root: python -m tests.stand.video_audio.build_atlas
Use --output DIR to stage the two skill directories outside the repository.
Use --sources DIR to export every synthetic source as WAV.
Use --holdout DIR to render an independent example outside the teaching atlas.
The generated signals and their renders are dedicated to the public domain (CC0).
"""
import argparse
import hashlib
import io
import json
import math
import random
import struct
import unittest
import wave
from dataclasses import dataclass
from pathlib import Path

from tests.base import ROOT
from tests.stand.video_audio._support import VideoAudioStandCase

GRAPH = 'audio-reading-spectrogram'
TEXT = 'audio-reading-text-spectrogram'
SKILLS = Path(ROOT) / 'modules/video_audio/.skills'
TAU = math.tau
OPTIONS = None


@dataclass(frozen=True)
class Case:
    name: str
    rate: int
    source_seconds: float
    start: float
    end: float
    rows: int
    make: object
    channels: int = 1
    ship_source: str = ''


class Signal:
    def __init__(self, rate, duration, channels):
        self.rate = rate
        self.channels = [[0.0] * round(rate * duration) for _ in range(channels)]

    def add(self, start, duration, sound, *, channel=0):
        target = self.channels[channel]
        first, count = round(start * self.rate), round(duration * self.rate)
        for i in range(count):
            target[first + i] += sound(i / self.rate)

    def wav(self):
        data = bytearray()
        for row in zip(*self.channels, strict=True):
            for value in row:
                data.extend(struct.pack('<h', round(32767 * max(-1, min(1, value)))))
        target = io.BytesIO()
        with wave.open(target, 'wb') as stream:
            stream.setparams((len(self.channels), 2, self.rate, 0, 'NONE', 'not compressed'))
            stream.writeframes(data)
        return target.getvalue()


def gate(t, duration, edge=0.012):
    return max(0.0, min(1.0, t / edge, (duration - t) / edge))


def sine(hz, t):
    return math.sin(TAU * hz * t)


def tone_glide(sig):
    sig.add(22, 4, lambda t: 0.42 * gate(t, 4) * sine(440, t))
    # Phase integral for a linear increase from 440 Hz to 1320 Hz in one second.
    sig.add(26, 1, lambda t: 0.40 * gate(t, 1) * sine(440 + 440 * t, t))
    sig.add(27, 0.65, lambda t: 0.40 * gate(t, 0.65) * sine(1320, t))


def voice_model(formants):
    f0 = 140
    partials = []
    for h in range(1, 30):
        hz = h * f0
        weight = sum(math.exp(-((hz - centre) / width) ** 2) for centre, width in formants)
        partials.append((hz, (0.08 + weight) / math.sqrt(h)))
    scale = 0.50 / sum(weight for _, weight in partials)
    return lambda t: scale * gate(t, 0.82, 0.035) * sum(weight * sine(hz, t) for hz, weight in partials)


def noise_shape(seed, low_mix=0.0):
    rng = random.Random(seed)
    previous = 0.0

    def sample():
        nonlocal previous
        white = rng.uniform(-1.0, 1.0)
        result = white + low_mix * previous
        previous = white
        return result / (1 + abs(low_mix))

    return sample


def vowel_hiss(sig):
    sig.add(0.12, 0.82, voice_model(((680, 110), (1150, 170), (2550, 260))))
    sig.add(1.04, 0.82, voice_model(((300, 90), (2250, 160), (2950, 230))))
    noise = noise_shape(21, -0.95)
    sig.add(1.96, 0.60, lambda t: 0.40 * gate(t, 0.6, 0.045) * noise())


def struck(t, hz, partials, edge=0.004):
    level = min(1.0, t / edge)
    return level * sum(amplitude * math.exp(-decay * t) * sine(hz * ratio, t)
                       for ratio, amplitude, decay in partials)


def pluck_piano(sig):
    pluck = ((1, .23, 2.6), (2, .17, 4.6), (3, .11, 9.0), (5, .06, 14), (7, .06, 22))
    piano = ((1, .26, 1.5), (2.003, .17, 2.3), (3.012, .09, 4), (4.029, .08, 5.7), (6.083, .05, 10))
    sig.add(.12, 1.4, lambda t: gate(t, 1.4) * struck(t, 330, pluck))
    sig.add(1.65, 1.4, lambda t: gate(t, 1.4) * struck(t, 330, piano))


def bow_breath(sig):
    breath = noise_shape(41, .25)

    def bowed(t):
        # 6 Hz vibrato with phase modulation.
        return min(1, t / .15) * gate(t, 1.26, .06) * sum(
            .30 / h * math.sin(h * (TAU * 261.6 * t + .8 * sine(6, t))) for h in range(1, 14))

    def blown(t):
        return min(1, t / .1) * gate(t, 1.26, .065) * (
            .32 * sine(261.6, t) + .10 * sine(523.2, t) + .045 * sine(784.8, t) + .16 * breath())

    sig.add(.12, 1.26, bowed)
    sig.add(1.62, 1.26, blown)


def drums(sig):
    snare, hat = noise_shape(51, .20), noise_shape(52, -.95)
    for start in (.15, 2.15):
        sig.add(start, .46, lambda t: .64 * gate(t, .46, .003) * math.exp(-9*t) *
                math.sin(TAU * (58*t + 28 * (1 - math.exp(-19*t)) / 19)))
    for start in (.85, 2.32):
        sig.add(start, .30, lambda t: gate(t, .30, .002) * math.exp(-18*t) *
                (.48 * snare() + .14 * sine(185, t)))
    for start in (1.55, 2.23, 2.50):
        sig.add(start, .23, lambda t: gate(t, .23, .002) * math.exp(-18*t) * .42 * hat())


def noise_hum(sig):
    rng = random.Random(61)
    held = [0.0] * 8
    age = 0

    def pink(t):
        nonlocal age
        # Held octave layers give a reproducible approximation of a 1/f spectrum.
        for octave in range(len(held)):
            if age % (1 << octave) == 0:
                held[octave] = rng.uniform(-1.0, 1.0)
        age += 1
        return .085 * gate(t, .86) * sum(held)

    sig.add(.12, .86, lambda t: .34 * gate(t, .86) * rng.uniform(-1, 1))
    sig.add(1.06, .86, pink)
    sig.add(2.00, .86, lambda t: .27 * gate(t, .86) *
            (sine(120, t) + .44 * sine(240, t) + .23 * sine(360, t) + .13 * sine(480, t)))


def rhythm_mechanism(sig):
    noise = noise_shape(70, -.45)
    for step, hz in enumerate((330, 440, 392, 523, 392, 440, 330, 392)):
        start = .12 + step * .24
        sig.add(start, .20, lambda t, hz=hz: gate(t, .2) * math.exp(-6*t) *
                (.34 * sine(hz, t) + .10 * sine(2 * hz, t)))
        if step % 2 == 0:
            sig.add(start, .10, lambda t: .30 * gate(t, .1, .002) * math.exp(-25*t) * noise())
    for step in range(8):
        sig.add(2.2 + step * .18, .055, lambda t: gate(t, .055, .003) * math.exp(-34*t) *
                (.36 * sine(1120, t) + .10 * sine(2240, t)))


def stereo_attack(sig):
    sig.add(.12, 1.75, lambda t: .09 * gate(t, 1.75) * sine(340, t))
    noise = noise_shape(82, -.75)
    sig.add(.52, .012, lambda t: .74 * gate(t, .012, .001) * noise(), channel=1)
    sig.add(1.15, .52, lambda t: gate(t, .52) * struck(t, 340, ((1, .4, 8), (3, .23, 14), (6, .16, 25))))


def independent(sig):
    noise = noise_shape(147, -.48)
    sig.add(.24, 1.04, lambda t: .19 * gate(t, 1.04) * sine(677 - 125 * t, t), channel=1)
    sig.add(.89, .018, lambda t: .53 * gate(t, .018, .001) * noise())


CASES = (
    Case('tone-glide', 8000, 28, 24, 27, 6, tone_glide, ship_source=TEXT),
    Case('vowel-hiss', 16000, 3, 0, 3, 36, vowel_hiss),
    Case('pluck-piano', 16000, 3.2, 0, 3.2, 40, pluck_piano),
    Case('bow-breath', 16000, 3, 0, 3, 36, bow_breath),
    Case('drum-kit', 16000, 3, 0, 3, 36, drums),
    Case('noise-hum', 16000, 3, 0, 3, 36, noise_hum),
    Case('rhythm-mechanism', 16000, 3.6, 0, 3.6, 42, rhythm_mechanism),
    Case('stereo-attack', 16000, 2, 0, 2, 36, stereo_attack, 2, GRAPH),
)
HOLDOUT = Case('independent', 16000, 1.5, 0, 1.5, 38, independent, 2)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(folder, name, data):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)


class BuildAtlas(VideoAudioStandCase):
    MODULES = ('video_audio', 'images')
    OVERRIDES = {'block_header_size': 4096}

    async def test_build(self):
        options = OPTIONS
        cases = (HOLDOUT,) if options.holdout else CASES
        graph_assets = options.holdout or options.output / GRAPH / 'assets'
        text_assets = options.holdout or options.output / TEXT / 'assets'
        records = []
        for case in cases:
            with self.subTest(case=case.name):
                signal = Signal(case.rate, case.source_seconds, case.channels)
                case.make(signal)
                source = signal.wav()
                chunk = self.chunk(source, 'audio/wav', 'wav')
                raw = await self.effector('converter_audio_window').invoke_async(
                    chunk, {'from_ms': case.start * 1000, 'to_ms': case.end * 1000})
                settings = self.state.SETTINGS.spectrogram
                view = await self.effector('converter_audio_spectrogram').invoke_async(raw, {'axes': True})
                picture = await self.effector('encoder_image_png').invoke_async(view)
                ascii_view = await self.effector('converter_audio_spectrogram_text').invoke_async(
                    raw, {'profile': 'auto', 'rows': case.rows})
                png, text = bytes(await picture.read_all_async()), ascii_view.text.encode('utf-8')
                self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertIn('ASCII spectrogram', ascii_view.text)
                self.assertEqual(self.pcm.info(raw)['duration_ms'], (case.end - case.start) * 1000)
                write(graph_assets, case.name + '.png', png)
                write(text_assets, case.name + '.txt', text)
                if case.ship_source:
                    write(graph_assets if case.ship_source == GRAPH else text_assets, case.name + '.wav', source)
                if options.sources or options.holdout:
                    write(options.sources or options.holdout, case.name + '.wav', source)
                head = next(line for line in ascii_view.text.splitlines() if 'time = start of the row' in line)
                widths = struct.unpack_from('>II', png, 16)
                records.append({
                    'id': case.name,
                    'source': case.make.__name__,
                    'source_seconds': case.source_seconds,
                    'sample_rate_hz': case.rate,
                    'from_s': case.start,
                    'to_s': case.end,
                    'sample_window': [round(case.start * case.rate), round(case.end * case.rate)],
                    'channels': case.channels,
                    'png_settings': {'axes': True, 'canvas_pixels': settings.canvas_pixels, 'channel_mode': 'panels'},
                    'png_size_px': widths,
                    'png_view': view.meta.find_visible('video_audio.spectrogram_summary')[1],
                    'text_settings': {'profile': 'auto', 'rows': case.rows, 'musical': False,
                                      'bands_per_octave': self.audio.TextSpectrogram().bands_per_octave,
                                      'pitch_events': False},
                    'text_view': head,
                    'sha256': {'wav': digest(source), 'png': digest(png), 'text': digest(text)},
                })
        metadata = {'generator_sha256': digest(Path(__file__).read_bytes()), 'license': 'CC0-1.0', 'pairs': records}
        target = options.holdout or options.output / GRAPH / 'references'
        write(target, 'pairs.json', (json.dumps(metadata, indent=2, ensure_ascii=False) + '\n').encode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=SKILLS)
    parser.add_argument('--sources', type=Path)
    parser.add_argument('--holdout', type=Path)
    OPTIONS = parser.parse_args()
    unittest.main(argv=[__file__])
