# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы замера коротких звуков на стенде (microaudio 1.3.0): `audio_measure`, `audio_compare`, `audio_summarize` и
новые ручки текстовой спектрограммы. Сигналы синтезируются в тесте (тон, гейт, противофазное стерео, FM), ответ тула —
текст с ожидаемыми ключевыми числами; отказы — текстом, не исключением.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import math
import struct

from tests.stand.video_audio._support import VideoAudioStandCase

RATE = 48000


def wav_bytes(left, right=None, ms=300, rate=RATE):
    """WAV s16 из функций времени (секунды) `left(t)` и `right(t)`."""
    count = int(rate * ms / 1000)
    frames = bytearray()
    for index in range(count):
        t = index / rate
        frames += struct.pack('<h', int(max(-1.0, min(1.0, left(t))) * 32000))
        if right is not None:
            frames += struct.pack('<h', int(max(-1.0, min(1.0, right(t))) * 32000))
    channels = 1 if right is None else 2
    head = (b'RIFF' + struct.pack('<I', 36 + len(frames)) + b'WAVEfmt '
            + struct.pack('<IHHIIHH', 16, 1, channels, rate, rate * 2 * channels, 2 * channels, 16) + b'data'
            + struct.pack('<I', len(frames)))
    return head + bytes(frames)


def tone(t):
    return 0.5 * math.sin(2 * math.pi * 1000 * t)


def gate(t):
    return 0.5 * math.sin(2 * math.pi * 1000 * t) * (1.0 if 0.01 < t < 0.08 else 0.0)


def fm(t):
    return 0.5 * math.sin(2 * math.pi * 1065 * t + 0.8 * math.sin(2 * math.pi * 80 * t))


def anti_left(t):
    return 0.4 * math.sin(2 * math.pi * 300 * t)


def anti_right(t):
    return -0.4 * math.sin(2 * math.pi * 300 * t)


class MeasureStand(VideoAudioStandCase):
    async def text(self, name, **arguments):
        (answer,) = await self.answer(name, **arguments)
        return answer.text

    async def test_registered_with_the_analyzers(self):
        for tool in ('audio_measure', 'audio_compare', 'audio_summarize'):
            self.assertIn(tool, self.state.TOOLS)
        for name in ('analyzer_audio_loudness', 'analyzer_audio_stereo', 'analyzer_audio_envelope',
                     'analyzer_audio_pitch_events', 'analyzer_audio_partials', 'analyzer_audio_summary',
                     'analyzer_audio_comparison'):
            self.assertIn(name, self.state.EFFECTORS)

    async def test_summary_of_a_tone_by_default(self):
        text = await self.text('audio_measure', audio=(self.chunk(wav_bytes(tone), 'audio/wav', 'wav'),))
        self.assertIn('Summary of a set of sounds', text)
        self.assertIn('pure tone', text)
        self.assertIn('1000', text)

    async def test_loudness_and_partials_of_a_tone(self):
        text = await self.text('audio_measure', audio=(self.chunk(wav_bytes(tone), 'audio/wav', 'wav'),),
                               what='loudness, partials')
        # Синус 0,5 × 32000/32768 полной шкалы — −6,2 дБFS; громкость синуса 1 кГц — пик минус 3,01 дБ: −9,2 LUFS.
        self.assertIn('whole sound, LUFS       | -9.2', text)
        self.assertIn('true peak, dBTP         | -6.2', text)
        self.assertIn('pure tone', text)
        self.assertIn('End of loudness.', text)
        self.assertIn('End of partials.', text)

    async def test_envelope_of_a_gate(self):
        text = await self.text('audio_measure', audio=(self.chunk(wav_bytes(gate, ms=200), 'audio/wav', 'wav'),),
                               what='envelope', band='800-1200')
        self.assertIn('gate-hold', text)
        self.assertIn('hold ends (-6 dB)', text)
        self.assertIn('band 800-1200 Hz', text)

    async def test_stereo_of_antiphase_and_of_mono(self):
        anti = self.chunk(wav_bytes(anti_left, anti_right), 'audio/wav', 'wav')
        text = await self.text('audio_measure', audio=(anti,), what='stereo')
        self.assertIn('antiphase', text)
        self.assertIn('-1.00', text)
        text = await self.text('audio_measure', audio=(self.chunk(wav_bytes(tone), 'audio/wav', 'wav'),),
                               what='stereo')
        self.assertIn('the sound is mono', text)

    async def test_pitch_of_fm(self):
        text = await self.text('audio_measure', audio=(self.chunk(wav_bytes(fm), 'audio/wav', 'wav'),), what='pitch')
        self.assertIn('mod', text)
        self.assertRegex(text, r'\b(79|80|81)(\.\d)? Hz')

    async def test_fragment_and_channel(self):
        anti = self.chunk(wav_bytes(anti_left, anti_right), 'audio/wav', 'wav')
        text = await self.text('audio_measure', audio=(anti,), what='partials', channel='1',
                               **{'from': '0.05', 'to': '0.25'})
        self.assertIn('300', text)

    async def test_refusals_are_text(self):
        wav = self.chunk(wav_bytes(tone), 'audio/wav', 'wav')
        cases = (({'what': 'colour'}, 'what:'), ({'channel': '1'}, 'no channel 1'),
                 ({'band': '7000-5000'}, 'high edge'), ({'band': '5000'}, 'low-high'),
                 ({'from': '0.5'}, 'fragment is empty'), ({'channel': '1.5'}, 'whole number'))
        for arguments, marker in cases:
            text = await self.text('audio_measure', audio=(wav,), **arguments)
            self.assertIn(marker, text, arguments)
        long_ = self.wav(seconds=21.0, rate=8000)
        self.assertIn('at most 20 s', await self.text('audio_measure', audio=(long_,)))
        self.assertIn('pure tone', await self.text('audio_measure', audio=(long_,), **{'from': '1', 'to': '2'}))
        self.assertIn('is not audio', await self.text('audio_measure', audio=(self.chunk(b'x' * 100, 'audio/wav'),)))

    async def test_compare_two_variants(self):
        first = self.chunk(wav_bytes(gate, ms=200), 'audio/wav', 'wav')
        second = self.chunk(wav_bytes(fm, ms=200), 'audio/wav', 'wav')
        text = await self.text('audio_compare', audio=(first, second))
        self.assertIn('Comparison of two sounds', text)
        self.assertTrue(text.startswith('a = '))
        self.assertIn('FM tone', text)
        text = await self.text('audio_compare', audio=(first, second), align='0.01')
        self.assertIn('Comparison of two sounds', text)
        self.assertIn('exactly two', await self.text('audio_compare', audio=(first, second, first)))
        self.assertIn('align', await self.text('audio_compare', audio=(first, second), align='later'))
        self.assertIn('only sounds up to 20 s', await self.text('audio_compare', audio=(first, self.wav(seconds=21.0))))

    async def test_measure_accepts_exactly_twenty_seconds_and_keeps_absolute_time(self):
        sound = self.wav(seconds=21, rate=8000)
        text = await self.text('audio_measure', audio=(sound,), what='loudness', **{'from': '1', 'to': '21'})
        self.assertIn('End of loudness.', text)
        text = await self.text('audio_measure', audio=(sound,), what='envelope', **{'from': '17', 'to': '17.125'})
        self.assertIn('17000', text)
        text = await self.text('audio_spectrogram', audio=(sound,), **{'as': 'text', 'from': '17', 'to': '17.125'})
        self.assertIn('0:17', text)

    async def test_strip_keeps_audible_antiphase_channels(self):
        data = wav_bytes(anti_left, anti_right, ms=240)
        audio = self.chunk(data, 'audio/wav', 'wav')
        text = await self.text('audio_silence', audio=(audio,), threshold_db='-40', min_seconds='0.1')
        self.assertNotIn('silence', text.lower())
        (output,) = await self.answer('audio_strip_silence', audio=(audio,), threshold_db='-40', min_seconds='0.1')
        self.assertEqual(await output.read_all_async(), data)

    async def test_summarize_a_set(self):
        sounds = (self.chunk(wav_bytes(tone), 'audio/wav', 'wav'), self.chunk(wav_bytes(gate, ms=200), 'audio/wav', 'wav'),
                  self.chunk(wav_bytes(anti_left, anti_right), 'audio/wav', 'wav'))
        text = await self.text('audio_summarize', audio=sounds)
        self.assertIn('3 sounds', text)
        self.assertIn('gate-hold', text)
        self.assertIn('antiphase', text)
        self.assertIn('two or more', await self.text('audio_summarize', audio=sounds[:1]))
        self.assertIn('at most 16', await self.text('audio_summarize', audio=sounds[:1] * 17))

    async def test_short_profile_and_new_spectrogram_knobs(self):
        wav = self.chunk(wav_bytes(fm), 'audio/wav', 'wav')
        text = await self.text('audio_spectrogram', audio=(wav,), **{'as': 'text'})
        self.assertIn('profile: short', text)
        text = await self.text('audio_spectrogram', audio=(wav,), **{'as': 'text'}, pitch_events='true',
                               bands_per_octave='12')
        self.assertIn('Pitch events (ms)', text)
        text = await self.text('audio_spectrogram', audio=(wav,), **{'as': 'text'}, profile='music')
        self.assertNotIn('profile: short', text)
        self.assertIn('bands_per_octave', await self.text('audio_spectrogram', audio=(wav,), **{'as': 'text'},
                                                          bands_per_octave='49'))
        self.assertIn('profile', await self.text('audio_spectrogram', audio=(wav,), **{'as': 'text'},
                                                 profile='tiny'))
        self.assertEqual(self.notifications(self.kernel, 'errors.reported'), ())
