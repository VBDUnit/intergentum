# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы звука и спектрограммы (арх §9): в пуле воркеров; вход — любой поддержанный звук (закодированный
читается окнами и декодируется, сырой — из тела).

Числа (`{value: …}`): длительность, число отсчётов и дорожек, частота — по сведениям (у закодированного — `probe`, без
декода); пик и среднее (дБ полной шкалы), доля тишины — по отсчётам. Структуры: участки тишины, спектр (около 1000 пар
«частота — дБ»), DTMF, доминирующая частота.

Спектрограммы — звук для модели, которая его не слышит (арх §9.1): картинкой — сырьё `image/bgra8` площадью
`[spectrogram].canvas_pixels`, текстом — ASCII-спектрограмма либы в `[spectrogram].text_rows` строк (звук короче 0,5 с
— короткий профиль microaudio 1.3.0: строки по 2 мс, не больше 150); размер выхода от длины записи не зависит — потому
маршрутизируемы. Вход спектрограмм — сырьё (маршрутизатор ставит декодер перед)."""
import math

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Converter, Field, Schema, SingleShotSession
from modules.video_audio import formats, pcm, rawimage
from modules.video_audio.effectors.audio_common import audio_input, duration_ms, load_any, load_raw, mono, segments
from modules.video_audio.effectors.common import PROCESS_DURATION, PYTHON_COST, ChunkSource
from modules.video_audio.effectors import spectrogram_axes
from modules.video_audio.effectors.spectrogram_axes import canvas
from modules.video_audio.lib import microaudio

NUMBERS = ('duration_ms', 'sample_count', 'track_count', 'sample_rate', 'peak_db', 'mean_db', 'silence_ratio')
_FLOAT = Schema((Field('value', 'float'),))
_INT = Schema((Field('value', 'int'),))
#: Пол громкости: тишина в цифровом нуле — не минус бесконечность.
FLOOR_DB = -120.0


def info(chunk):
    """Сведения звука без декода: `{duration_ms, sample_count, track_count, sample_rate, sample_format}`."""
    if formats.is_pcm_hint(chunk.type_hint):
        meta = pcm.info(chunk)
        return {'duration_ms': meta['duration_ms'], 'sample_count': max(t['samples'] for t in meta['tracks']),
                'track_count': len(meta['tracks']), 'sample_rate': meta['sample_rate_hz'],
                'sample_format': meta['sample_format']}
    probed = microaudio.probe(ChunkSource(chunk))
    return {'duration_ms': float(probed.duration_ms or 0.0), 'sample_count': int(probed.declared_samples or 0),
            'track_count': probed.track_count, 'sample_rate': probed.sample_rate,
            'sample_format': probed.sample_format}


def _window(sound, from_ms, to_ms):
    if from_ms <= 0 and to_ms < 0:
        return sound
    return microaudio.cut(sound, max(0.0, from_ms), None if to_ms < 0 else to_ms, units='ms')


def silence_ratio(sound, threshold_db):
    total = duration_ms(sound)
    return microaudio.total_silence_ms(sound, threshold_db, measure='max_rms') / total if total > 0 else 1.0


class NumberSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        what = parameters['measure']
        if what in ('duration_ms', 'sample_count', 'track_count', 'sample_rate'):
            return {'value': info(input)[what]}
        sound = load_any(input)
        if what == 'peak_db':
            return {'value': max(FLOOR_DB, microaudio.peak_db(sound))}
        if what == 'mean_db':
            return {'value': max(FLOOR_DB, microaudio.rms_db(sound))}
        return {'value': silence_ratio(sound, parameters['threshold_db'])}


class SilenceSegmentsSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = load_any(input)
        found = segments(sound, parameters['threshold_db'], parameters['min_seconds'])
        return {'segments': [{'start_s': s['start_ms'] / 1000.0, 'end_s': s['end_ms'] / 1000.0,
                              'is_silent': s['silent']} for s in found],
                'duration_s': duration_ms(sound) / 1000.0}


class SpectrumSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        track = mono(_window(load_any(input), parameters['from_ms'], parameters['to_ms']))
        pairs = microaudio.spectrum(track, 2048)
        dominant = microaudio.dominant_freq(track) if track.sample_count else 0.0
        return {'pairs': [[round(hz, 3), round(max(FLOOR_DB, db), 2)] for hz, db in pairs],
                'dominant_hz': float(dominant)}


class DominantSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = _window(load_any(input), parameters['from_ms'], parameters['to_ms'])
        index = parameters['track']
        track = mono(sound) if index < 0 else sound.tracks[min(index, len(sound.tracks) - 1)]
        return {'value': float(microaudio.dominant_freq(track)) if track.sample_count else 0.0}


class DtmfSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = load_any(input)
        first = sound.tracks[0]
        second = sound.tracks[1] if parameters['two_tracks'] and len(sound.tracks) > 1 else None
        tones = microaudio.detect_dtmf(first, second, parameters['inverted'] and second is not None)
        return {'tones': [{'symbol': tone['symbol'], 'start_s': tone['start_ms'] / 1000.0,
                           'end_s': tone['end_ms'] / 1000.0} for tone in tones]}


class InfoSession(SingleShotSession):
    """Сведения целиком для тула `audio_info`: формат и разновидность, частота, каналы, формат отсчёта, длительность,
    битрейт, пик и среднее (дБ), доля тишины."""

    @audio_input
    def process(self, input, parameters):
        found = info(input)
        if formats.is_pcm_hint(input.type_hint):
            name, subtype = 'pcm', input.type_hint
        else:
            probed = microaudio.probe(ChunkSource(input))
            name, subtype = probed.format, probed.subtype or ''
        sound = load_any(input)
        seconds = found['duration_ms'] / 1000.0
        return {'format': name, 'subtype': subtype, 'sample_rate': found['sample_rate'],
                'track_count': found['track_count'], 'sample_format': found['sample_format'],
                'duration_ms': found['duration_ms'],
                'bitrate_kbps': input.size * 8 / seconds / 1000.0 if seconds > 0 else 0.0,
                'peak_db': max(FLOOR_DB, microaudio.peak_db(sound)), 'mean_db': max(FLOOR_DB, microaudio.rms_db(sound)),
                'silence_ratio': silence_ratio(sound, parameters['threshold_db'])}


class TracksSession(SingleShotSession):
    """По дорожке: номер, роль, частота, формат, длительность, пик и среднее (дБ полной шкалы)."""

    @audio_input
    def process(self, input, parameters):
        sound = load_any(input)
        return {'tracks': [{'index': index, 'role': track.channel_role, 'sample_rate': track.sample_rate,
                            'sample_format': track.sample_format,
                            'duration_ms': track.sample_count * 1000.0 / track.sample_rate,
                            'peak_db': max(FLOOR_DB, microaudio.peak_db(track)),
                            'mean_db': max(FLOOR_DB, microaudio.rms_db(track))}
                           for index, track in enumerate(sound.tracks)]}


class BandPeakSession(SingleShotSession):
    """Пик частоты по всем дорожкам: биквадратный фильтр с добротностью `q` (дБ полной шкалы)."""

    @audio_input
    def process(self, input, parameters):
        sound = load_any(input)
        return {'value': max(max(FLOOR_DB, microaudio.band_amplitude_db(track, parameters['frequency'],
                                                                         parameters['q']))
                             for track in sound.tracks)}


def _view_bounds(parameters, rate, samples):
    start, end = parameters['from_ms'], parameters['to_ms']
    if not math.isfinite(start) or not math.isfinite(end):
        raise microaudio.ArgumentError('time bounds must be finite')
    duration = samples * 1000 / rate
    first = round(max(0, min(start, duration)) * rate / 1000)
    last = samples if end < 0 else round(min(end, duration) * rate / 1000)
    if last <= first:
        raise microaudio.ArgumentError('empty time range')
    return first * 1000 / rate, last * 1000 / rate, last - first


class SpectrogramImageSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = load_raw(input)
        pixels = parameters['canvas_pixels']
        width, height = canvas(pixels)
        visualizer = microaudio.SpectreVisualizer('bgra8')
        rate = sound.tracks[0].sample_rate
        max_samples = max(track.sample_count for track in sound.tracks)
        start, end, count = _view_bounds(parameters, rate, max_samples)
        window = max(16, min(count, rate * 120 // 1000))
        visualizer.fft_size = min(visualizer.fft_size, 1 << (window.bit_length() - 1))
        tracks = [microaudio.pad(track, after=max_samples - track.sample_count) if track.sample_count < max_samples
                  else track for track in sound.tracks]
        if parameters['axes']:
            layout = spectrogram_axes.layout(width, height, pixels, sound.track_count)
            if layout.plot_size[0] < 32 or layout.plot_size[1] < sound.track_count:
                raise microaudio.ArgumentError('canvas is too small for the spectrogram axes')
            if layout.plot_size[1] < sound.track_count * 2:
                visualizer.channel_padding = 0
            plot, metadata = visualizer.render(tracks, layout.plot_size, start, end)
            w, h, data = spectrogram_axes.draw(layout, plot, metadata, sound.extra.get('time_origin_ms', 0),
                                              sound.extra.get('time_basis'))
        else:
            (w, h, _, data), metadata = visualizer.render(tracks, (width, height), start, end)
        result = rawimage.to_chunk(w, h, [bytes(data)], source_format='spectrogram')
        result.meta.set(AREA_SEMILOCAL, spectrogram_axes.SUMMARY, spectrogram_axes.summary(
            metadata, sound.extra.get('time_origin_ms', 0), sound.extra.get('time_basis')))
        return result


#: Короче — короткий профиль текстовой спектрограммы при `profile = 'auto'` (microaudio 1.3.0: строки по 2 мс, малое
#: окно, атаки в мс — для звуков интерфейса и сигналов).
SHORT_VIEW_MS = 500.0


def text_rows(profile, view_ms, rows):
    """Строк текстовой спектрограммы: короткий профиль (заказан или сам на виде короче 0,5 с) — `None`, либа берёт
    строки по 2 мс сама; иначе — `[spectrogram].text_rows` (длина текста не зависит от длины записи)."""
    if profile == 'short' or profile == 'auto' and view_ms < SHORT_VIEW_MS:
        return None
    return rows


class SpectrogramTextSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = load_raw(input)
        renderer = microaudio.TextSpectrogram()
        renderer.musical = bool(parameters['musical'])
        renderer.profile = parameters['profile']
        renderer.pitch_events = bool(parameters['pitch_events'])
        if parameters['bands_per_octave'] > 0:
            renderer.bands_per_octave = parameters['bands_per_octave']
        rate = sound.tracks[0].sample_rate
        start, end, count = _view_bounds(parameters, rate, min(track.sample_count for track in sound.tracks))
        text, _ = renderer.render(sound, rows=text_rows(parameters['profile'], count * 1000 / rate, parameters['rows']),
                                  start_ms=start, end_ms=end)
        return TextChunk(text, type_hint='text/plain')


def _fragment():
    return (Field('from_ms', 'float', default=0.0), Field('to_ms', 'float', default=-1.0))


def effectors(settings):
    """Паспорта: числа → структуры → спектрограммы."""
    hints, silence = formats.AUDIO_HINTS, settings.silence
    common = dict(input_types=hints, execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION, cost=PYTHON_COST)
    made = []
    for what in NUMBERS:
        made.append(Analyzer(name=f'analyzer_audio_{what}', session=NumberSession,
                             parameters=(Field('measure', 'str', default=what),
                                         Field('threshold_db', 'float', default=silence.threshold_db)),
                             output_schema=_INT if what in ('sample_count', 'track_count', 'sample_rate') else _FLOAT,
                             **common))
    made += [
        Analyzer(name='analyzer_audio_silence_segments', session=SilenceSegmentsSession,
                 parameters=(Field('threshold_db', 'float', default=silence.threshold_db),
                             Field('min_seconds', 'float', default=silence.min_seconds)),
                 output_schema=Schema((Field('segments', 'list'), Field('duration_s', 'float'))), **common),
        Analyzer(name='analyzer_audio_spectrum', session=SpectrumSession, parameters=_fragment(),
                 output_schema=Schema((Field('pairs', 'list'), Field('dominant_hz', 'float'))), **common),
        Analyzer(name='analyzer_audio_dtmf', session=DtmfSession,
                 parameters=(Field('two_tracks', 'bool', default=False), Field('inverted', 'bool', default=False)),
                 output_schema=Schema((Field('tones', 'list'),)), **common),
        Analyzer(name='analyzer_audio_info', session=InfoSession,
                 parameters=(Field('threshold_db', 'float', default=silence.threshold_db),),
                 output_schema=Schema((Field('format', 'str'), Field('subtype', 'str'), Field('sample_rate', 'int'),
                                       Field('track_count', 'int'), Field('sample_format', 'str'),
                                       Field('duration_ms', 'float'), Field('bitrate_kbps', 'float'),
                                       Field('peak_db', 'float'), Field('mean_db', 'float'),
                                       Field('silence_ratio', 'float'))), **common),
        Analyzer(name='analyzer_audio_tracks', session=TracksSession,
                 output_schema=Schema((Field('tracks', 'list'),)), **common),
        Analyzer(name='analyzer_audio_band_peak_db', session=BandPeakSession,
                 parameters=(Field('frequency', 'float', default=1000.0), Field('q', 'float', default=1.0)),
                 output_schema=_FLOAT, **common),
        Analyzer(name='analyzer_audio_dominant_frequency', session=DominantSession,
                 parameters=_fragment() + (Field('track', 'int', default=-1),), output_schema=_FLOAT, **common),
    ]
    spectrogram = settings.spectrogram
    raw_pairs = tuple((hint, 'image/bgra8') for hint in formats.PCM_HINTS)
    text_pairs = tuple((hint, 'text/plain') for hint in formats.PCM_HINTS)
    pool = dict(execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION, cost=PYTHON_COST, routable=True,
                lossy=True)
    made += [
        Converter(name='converter_audio_spectrogram', session=SpectrogramImageSession, pairs=raw_pairs,
                  parameters=(Field('canvas_pixels', 'int', default=spectrogram.canvas_pixels),
                              Field('axes', 'bool', default=False)) + _fragment(),
                  **pool),
        Converter(name='converter_audio_spectrogram_text', session=SpectrogramTextSession, pairs=text_pairs,
                  parameters=(Field('rows', 'int', default=spectrogram.text_rows),
                              Field('musical', 'bool', default=False), Field('profile', 'str', default='auto'),
                              Field('bands_per_octave', 'int', default=0),
                              Field('pitch_events', 'bool', default=False)) + _fragment(), **pool),
    ]
    return made
