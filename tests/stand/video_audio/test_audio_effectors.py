# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Звуковые эффекторы на стенде (арх §9): декод окнами в сырьё с метой, кодирование, маршрут «mp3 → PCM → wav»,
доводчик, вырезание тишины, инструкция шагов, склейка и сложение, генератор, анализаторы, спектрограммы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.video_audio._support import VideoAudioStandCase


class AudioEffectorsStand(VideoAudioStandCase):
    async def raw(self, chunk):
        name = {'audio/wav': 'decoder_audio_wav', 'audio/mpeg': 'decoder_audio_mpeg'}[chunk.type_hint]
        return await self.effector(name).invoke_async(chunk)

    async def test_decode_encode_round_trip(self):
        source = self.wav(seconds=0.5, rate=8000, channels=2)
        raw = await self.raw(source)
        self.assertEqual(raw.type_hint, 'audio/pcm_s16')
        meta = self.pcm.info(raw)
        self.assertEqual((meta['sample_rate_hz'], len(meta['tracks']), meta['tracks'][0]['samples']), (8000, 2, 4000))
        self.assertEqual(meta['source_format'], 'wav')
        wav = await self.effector('encoder_audio_wav').invoke_async(raw)
        self.assertEqual(bytes(await wav.read_all_async()), bytes(await source.read_all_async()))
        mp3 = await self.effector('encoder_audio_mpeg').invoke_async(raw)       # 8000 Гц → ресемплинг к 16000
        self.assertEqual(self.audio.probe(bytes(await mp3.read_all_async())).sample_rate, 16000)
        for name in ('flac', 'aac', 'ogg'):
            decoded = await self.effector(f'decoder_audio_{name}').invoke_async(
                self.golden({'flac': 'voice.flac', 'aac': 'clip.aac', 'ogg': 'clip.ogg'}[name],
                            {'flac': 'audio/flac', 'aac': 'audio/aac', 'ogg': 'audio/ogg'}[name]))
            self.assertTrue(decoded.type_hint.startswith('audio/pcm_'), name)

    async def test_route_mp3_to_wav(self):
        route = self.kernel.multimodal.kernel_find_route_non_atomic('audio/mpeg', 'audio/wav')
        self.assertEqual(route.names, ('decoder_audio_mpeg', 'encoder_audio_wav'))
        converted = await self.kernel.multimodal.kernel_build_chain_atomic(route.names).run_async(self.mp3(seconds=0.3))
        self.assertEqual(self.audio.sniff(bytes(await converted.read_all_async())), 'wav')

    async def test_audio_sample_clock_survives_windows_edits_and_wav_round_trip(self):
        pulse = self.audio.fade_out(self.sound(seconds=0.4, freq=1200), 400)
        sound = self.audio.mix(self.sound(seconds=40, amplitude=0), pulse, position=13200, units='ms')
        wav = self.chunk(self.audio.encode(sound, 'wav'), 'audio/wav', 'wav')
        window = self.effector('converter_audio_window')
        measure = self.effector('analyzer_audio_envelope')
        first = await window.invoke_async(wav, {'from_ms': 12000.0, 'to_ms': 14000.0})
        raw = await window.invoke_async(first, {'from_ms': 500.0, 'to_ms': 1500.0})
        self.assertEqual(self.pcm.timeline(self.pcm.info(raw)),
                         {'time_origin_ms': 12500.0, 'source_duration_ms': 40000.0})
        peak = (await measure.invoke_async(raw))['values']['peak_ms']
        self.assertAlmostEqual(peak, 13200.0, delta=2.0)

        strip = self.effector('processor_audio_strip_silence')
        trimmed = await strip.invoke_async(raw, {'min_seconds': 0.1})
        self.assertEqual(self.pcm.info(trimmed)['time_origin_ms'], 13200.0)
        self.assertEqual((await measure.invoke_async(trimmed))['values']['peak_ms'], peak)

        apply = self.effector('processor_audio_apply')
        filtered = await apply.invoke_async(trimmed, {'steps': [{'op': 'resample', 'sample_rate': 11025},
                                                                {'op': 'gain', 'db': -3}]})
        self.assertEqual(self.pcm.timeline(self.pcm.info(filtered)), self.pcm.timeline(self.pcm.info(trimmed)))
        self.assertAlmostEqual(self.pcm.info(filtered)['duration_ms'], self.pcm.info(trimmed)['duration_ms'],
                               delta=1000.0 / 11025)
        resampled_peak = (await measure.invoke_async(filtered))['values']['peak_ms']
        self.assertAlmostEqual(resampled_peak, peak, delta=2.0)

        joined = await apply.invoke_async(raw, {'steps': [{'op': 'delete', 'from_ms': 200, 'to_ms': 400}]})
        self.assertEqual(self.pcm.timeline(self.pcm.info(joined)), {'time_basis': 'edited'})
        encoded = await self.effector('encoder_audio_wav').invoke_async(joined)
        (display,) = await self.answer('audio_measure', what='envelope', audio=(encoded,))
        self.assertIn('edited audio timeline', display.text)
        shifted = await window.invoke_async(encoded, {'from_ms': 100.0, 'to_ms': 600.0})
        self.assertEqual(self.pcm.timeline(self.pcm.info(shifted)),
                         {'time_basis': 'edited', 'time_origin_ms': 100.0, 'source_duration_ms': 800.0})
        text = await self.effector('converter_audio_spectrogram_text').invoke_async(shifted)
        self.assertIn('edited audio timeline', text.text)
        self.assertAlmostEqual((await measure.invoke_async(shifted))['values']['peak_ms'], peak - 12700.0,
                               delta=2.0)

        emptied = await apply.invoke_async(raw, {'steps': [{'op': 'delete', 'from_ms': 0, 'to_ms': 1000}]})
        self.assertEqual(self.pcm.info(emptied)['duration_ms'], 0)
        self.assertNotIn('time_origin_ms', self.pcm.info(emptied))

    async def test_fit_and_strip_silence(self):
        sound = self.audio.concat([self.sound(seconds=1.0, rate=48000, channels=2),
                                   self.audio.pad(self.sound(seconds=0.2, rate=48000, channels=2), 2000, 0,
                                                  units='ms')])
        raw = self.pcm.to_chunk(sound)
        raw = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            bytes(await raw.read_all_async()), type_hint=raw.type_hint, extension='pcm')
        from kernel.entities.meta import AREA_SEMILOCAL
        raw.meta.set(AREA_SEMILOCAL, self.pcm.PCM_KEY, self.pcm.describe(sound))
        fit = self.effector('processor_audio_fit')
        same = await fit.invoke_async(raw, {'max_duration_sec': 60, 'sample_rates': [48000], 'max_channels': 2,
                                            'max_bytes': 0})
        self.assertEqual(same.id, raw.id)
        small = await fit.invoke_async(raw, {'max_duration_sec': 1, 'sample_rates': [16000, 24000],
                                             'max_channels': 1, 'max_bytes': 0})
        meta = self.pcm.info(small)
        self.assertEqual((meta['sample_rate_hz'], len(meta['tracks'])), (24000, 1))
        self.assertAlmostEqual(meta['duration_ms'], 1000.0, delta=1.0)
        self.assertGreater(meta['trimmed_ms'], 2000)
        stripped = await self.effector('processor_audio_strip_silence').invoke_async(raw)
        meta = self.pcm.info(stripped)
        self.assertAlmostEqual(meta['stripped_ms'], 2000.0, delta=60.0)
        self.assertAlmostEqual(meta['duration_ms'], 1200.0, delta=60.0)

    async def test_apply_concat_merge_and_tone(self):
        raw = await self.raw(self.wav(seconds=0.5, rate=8000))
        quiet = await self.effector('processor_audio_apply').invoke_async(raw, {'steps': [
            {'op': 'gain', 'db': -20}, {'op': 'reverse_time'}, {'op': 'pad', 'after_ms': 100}]})
        peak = self.effector('analyzer_audio_peak_db')
        self.assertAlmostEqual((await peak.invoke_async(quiet))['value'], -26.0, delta=0.5)
        self.assertAlmostEqual(self.pcm.info(quiet)['duration_ms'], 600.0, delta=1.0)
        joined = await self.effector('processor_audio_concat').invoke_async([raw, raw], {'gap_ms': 250})
        self.assertAlmostEqual(self.pcm.info(joined)['duration_ms'], 1250.0, delta=1.0)
        merged = await self.effector('processor_audio_merge').invoke_async([raw, raw])
        self.assertEqual([t['role'] for t in self.pcm.info(merged)['tracks']], ['left', 'right'])
        tone = await self.effector('generator_audio_tone').invoke_async(
            {'wave': 'sine', 'frequency': 1000, 'seconds': 0.25, 'sample_rate': 8000})
        self.assertEqual(tone.type_hint, 'audio/pcm_f32')
        dominant = await self.effector('analyzer_audio_dominant_frequency').invoke_async(tone)
        self.assertAlmostEqual(dominant['value'], 1000.0, delta=10.0)

    async def test_analyzers_and_spectrograms(self):
        mp3 = self.mp3(seconds=1.0)
        self.assertAlmostEqual((await self.effector('analyzer_audio_duration_ms').invoke_async(mp3))['value'],
                               1000.0, delta=60.0)
        self.assertEqual((await self.effector('analyzer_audio_sample_rate').invoke_async(mp3))['value'], 44100)
        spectrum = await self.effector('analyzer_audio_spectrum').invoke_async(self.wav(seconds=0.5))
        self.assertGreater(len(spectrum['pairs']), 900)
        self.assertAlmostEqual(spectrum['dominant_hz'], 440.0, delta=10.0)
        raw = await self.raw(self.wav(seconds=0.5))
        image = await self.effector('converter_audio_spectrogram').invoke_async(raw, {'canvas_pixels': 20000})
        self.assertEqual(image.type_hint, 'image/bgra8')
        found, info = image.meta.find_visible('images.raw')
        self.assertTrue(found)
        self.assertEqual((info['width_px'], info['height_px']), (200, 100))
        text = await self.effector('converter_audio_spectrogram_text').invoke_async(raw, {'rows': 8})
        self.assertIn('spectrogram', text.text)
        route = self.kernel.multimodal.kernel_find_route_non_atomic('audio/wav', 'text/plain')
        self.assertEqual(route.names, ('decoder_audio_wav', 'converter_audio_spectrogram_text'))
