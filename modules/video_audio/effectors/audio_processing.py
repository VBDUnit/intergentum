# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики сырого звука и генератор тона (арх §9, §9.1): только «сырьё → сырьё», декод и кодирование вокруг них
ставят вызывающие (правила политик, тулы цепочкой). Получив не сырьё — ошибка «сначала декодируйте».

- `processor_audio_fit` — доводчик к пределам модели: длительность (обрезка с конца, в мете `trimmed_ms`), частота
  (вниз к ближайшей годной), каналы (сведение), вес сырья с запасом 2%; уже в пределах — входной чанк.
- `processor_audio_strip_silence` — вырезать тишину не короче `min_seconds` (порог — по среднему всех каналов, вырезка —
  у всех дорожек сразу, звук не разъезжается); в мете `stripped_ms`.
- `processor_audio_apply` — один обработчик на все операции с инструкцией `steps` (как `processor_image_apply`).
- `processor_audio_concat` / `processor_audio_merge` — набор сырых по времени подряд / дорожками параллельно; разные
  форматы — к качественнейшему (наибольшая частота, точнейший формат отсчёта, у `concat` — наибольшее число каналов).
- `generator_audio_tone` — структура `{wave, frequency, seconds, db, sample_rate}` → `audio/pcm_f32`."""
import math

from kernel.multimodal import (EXECUTION_POOL_ONLY, Field, Generator, Processor, Schema,
                               SingleShotSession)
from modules.video_audio import formats, pcm
from modules.video_audio.effectors.audio_common import audio_input, duration_ms, load_raw, map_tracks, raws, segments
from modules.video_audio.effectors.common import PROCESS_DURATION, PYTHON_COST
from modules.video_audio.lib import microaudio
from modules.video_audio.lib.microaudio.core.common import edited_timeline

RAW_WEIGHT_MARGIN = 1.02
WAVES = ('sine', 'square', 'triangle', 'sawtooth')
_LIB_WAVE = {'sine': 'sine', 'square': 'square', 'triangle': 'triangle', 'sawtooth': 'saw'}
BLEND_MODES = ('replace', 'add', 'average', 'max', 'min', 'subtract', 'multiply')
FILTER_KINDS = ('lowpass', 'highpass', 'bandpass', 'notch', 'peak', 'lowshelf', 'highshelf')
#: Точность форматов отсчёта по возрастанию — «качественнейший» при сведении разных входов.
_QUALITY = ('u8', 's16', 's24', 'f32', 's32', 'f64')


def _with_meta(sound, **extra):
    """Сырой чанк с дополнительными сведениями в `video_audio.pcm` (обрезано, вырезано)."""
    from kernel.entities.meta import AREA_SEMILOCAL
    chunk = pcm.to_chunk(sound)
    if extra:
        meta = pcm.describe(sound)
        meta.update(extra)
        chunk.meta.set(AREA_SEMILOCAL, pcm.PCM_KEY, meta)
    return chunk


# --- доводчик ---

def fit_plan(meta, parameters):
    """Что сделать, чтобы сырьё со сведениями `meta` влезло в пределы: `None` — уже в пределах, иначе словарь
    `{rate, channels, keep_ms}` (`keep_ms` — сколько оставить с начала; `None` — не резать)."""
    rate, tracks = meta['sample_rate_hz'], len(meta['tracks'])
    rates = sorted(int(value) for value in parameters['sample_rates'] or ())
    new_rate = rate
    if rates and rate not in rates:
        lower = [value for value in rates if value <= rate]
        new_rate = lower[-1] if lower else rates[0]
    channels = min(tracks, parameters['max_channels']) if parameters['max_channels'] > 0 else tracks
    duration = meta['duration_ms']
    keep = duration
    if parameters['max_duration_sec'] > 0:
        keep = min(keep, parameters['max_duration_sec'] * 1000.0)
    if parameters['max_bytes'] > 0:
        width = microaudio.bytes_per_sample(meta['sample_format'])
        per_ms = new_rate / 1000.0 * channels * width * RAW_WEIGHT_MARGIN
        keep = min(keep, math.floor(parameters['max_bytes'] / per_ms))
    if new_rate == rate and channels == tracks and keep >= duration:
        return None
    return {'rate': new_rate, 'channels': channels, 'keep_ms': keep if keep < duration else None}


class FitSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        plan = fit_plan(pcm.info(input), parameters)
        if plan is None:
            return input
        sound = load_raw(input)
        trimmed = 0.0
        if plan['keep_ms'] is not None:
            trimmed = duration_ms(sound) - plan['keep_ms']
            sound = microaudio.cut(sound, 0, plan['keep_ms'], units='ms')
        if plan['channels'] < len(sound.tracks):
            sound = microaudio.remix_channels(sound, 'mono' if plan['channels'] == 1 else 'stereo')
        if plan['rate'] != sound.tracks[0].sample_rate:
            sound = map_tracks(sound, lambda track: microaudio.resample(track, plan['rate']))
        return _with_meta(sound, trimmed_ms=trimmed) if trimmed > 0 else pcm.to_chunk(sound)


# --- тишина ---

def silent_ranges(sound, threshold_db, min_seconds):
    """Участки, где каждая дорожка тише порога, не короче `min_seconds`."""
    return [(segment['start_ms'], segment['end_ms']) for segment in segments(sound, threshold_db, min_seconds)
            if segment['silent']]


class StripSilenceSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sound = load_raw(input)
        ranges = silent_ranges(sound, parameters['threshold_db'], parameters['min_seconds'])
        if not ranges:
            return _with_meta(sound, stripped_ms=0.0)
        stripped = sum(end - start for start, end in ranges)
        return _with_meta(microaudio.delete(sound, ranges, units='ms'), stripped_ms=stripped)


# --- инструкция шагов ---

class StepError(ValueError):
    """Шаг инструкции `steps` неверен: что не так и в каком шаге."""


def _number(step, key, default=None):
    value = step.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StepError(f'step {step.get("op")!r}: {key} must be a number, got {value!r}')
    return float(value)


def _tone_track(like, wave, frequency, db):
    if wave not in WAVES:
        raise StepError(f'wave is one of {", ".join(WAVES)}, got {wave!r}')
    amplitude = microaudio.db_to_amplitude(db)
    return microaudio.synth(_LIB_WAVE[wave], frequency, like.sample_count, like.sample_rate, like.sample_format,
                            amplitude)


def _fit_length(track, count):
    """Дорожка ровно в `count` отсчётов: длиннее — обрезать, короче — дополнить тишиной."""
    if track.sample_count > count:
        return microaudio.cut(track, 0, count)
    if track.sample_count < count:
        return microaudio.pad(track, 0, count - track.sample_count)
    return track


def _blend(track, other, mode):
    if mode not in BLEND_MODES:
        raise StepError(f'mode is one of {", ".join(BLEND_MODES)}, got {mode!r}')
    other = other if other.sample_format == track.sample_format else microaudio.convert(other, track.sample_format)
    if other.sample_rate != track.sample_rate:
        other = microaudio.resample(other, track.sample_rate)
    return microaudio.blend(track, _fit_length(other, track.sample_count), mode)


def apply_step(sound, step, others):
    """Один шаг инструкции над звуком либы → новый звук."""
    op = step.get('op')
    if op == 'gain':
        return map_tracks(sound, lambda t: microaudio.gain_db(t, _number(step, 'db')))
    if op == 'invert_value':
        return map_tracks(sound, microaudio.invert_value)
    if op == 'reverse_time':
        reversed_sound = map_tracks(sound, microaudio.reverse_time)
        reversed_sound.extra = edited_timeline(sound.extra)
        return reversed_sound
    if op == 'limiter':
        return map_tracks(sound, lambda t: microaudio.limiter(t, _number(step, 'threshold_db', 0.0),
                                                              _number(step, 'drive', 0.0)))
    if op == 'biquad':
        kind = step.get('kind')
        if kind not in FILTER_KINDS:
            raise StepError(f'biquad kind is one of {", ".join(FILTER_KINDS)}, got {kind!r}')
        return map_tracks(sound, lambda t: microaudio.biquad(t, kind, _number(step, 'frequency'),
                                                             _number(step, 'q', 0.7071067811865476),
                                                             _number(step, 'gain_db', 0.0)))
    if op == 'equalizer':
        bands = [(band[0], float(band[1]), float(band[2]), float(band[3])) for band in step.get('bands') or ()]
        if not bands:
            raise StepError('equalizer needs bands: [[kind, frequency, q, gain_db], …]')
        return map_tracks(sound, lambda t: microaudio.equalizer(t, bands))
    if op == 'resample':
        rate = int(_number(step, 'sample_rate'))
        return map_tracks(sound, lambda t: microaudio.resample(t, rate))
    if op == 'sample_format':
        target = step.get('format')
        if target not in formats.PCM_FORMATS:
            raise StepError(f'format is one of {", ".join(formats.PCM_FORMATS)}, got {target!r}')
        return map_tracks(sound, lambda t: microaudio.convert(t, target))
    if op == 'remix':
        layout = step.get('layout', 'stereo')
        if layout not in ('mono', 'stereo'):
            raise StepError(f'remix layout is mono or stereo, got {layout!r}')
        return microaudio.remix_channels(sound, layout)
    if op == 'fade':
        made = sound
        if _number(step, 'in_ms', 0.0) > 0:
            made = microaudio.fade_in(made, _number(step, 'in_ms'))
        if _number(step, 'out_ms', 0.0) > 0:
            made = microaudio.fade_out(made, _number(step, 'out_ms'))
        return made
    if op == 'cut':
        end = step.get('to_ms')
        return microaudio.cut(sound, _number(step, 'from_ms', 0.0), None if end is None else float(end), units='ms')
    if op == 'delete':
        return microaudio.delete(sound, [(_number(step, 'from_ms'), _number(step, 'to_ms'))], units='ms')
    if op == 'pad':
        return microaudio.pad(sound, _number(step, 'before_ms', 0.0), _number(step, 'after_ms', 0.0), units='ms')
    if op == 'fill':
        return map_tracks(sound, lambda t: microaudio.fill_track(t, _number(step, 'value', 0.0)))
    if op == 'tone':
        wave, frequency, db = step.get('wave', 'sine'), _number(step, 'frequency'), _number(step, 'db', -6.0)
        mode = step.get('mode', 'add')
        return map_tracks(sound, lambda t: _blend(t, _tone_track(t, wave, frequency, db), mode))
    if op == 'mix':
        index = int(_number(step, 'with', 1))
        if not 1 <= index < len(others) + 1:
            raise StepError(f'mix: input #{index} does not exist (inputs after the first: {len(others)})')
        other = others[index - 1]
        mode = step.get('mode', 'add')
        made = []
        for number, track in enumerate(sound.tracks):
            source = other.tracks[min(number, len(other.tracks) - 1)]
            out = _blend(track, source, mode)
            out.channel_role = track.channel_role
            made.append(out)
        return microaudio.Sound(made, source_format=sound.source_format, extra=edited_timeline(sound.extra))
    raise StepError(f'unknown step op {op!r}')


class ApplySession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sounds = raws(input)
        sound, others = sounds[0], sounds[1:]
        for step in parameters['steps']:
            if not isinstance(step, dict):
                raise StepError(f'every step is a dictionary {{op, …}}, got {step!r}')
            sound = apply_step(sound, step, others)
        return pcm.to_chunk(sound)


# --- набор входов ---

def common_shape(sounds):
    """Качественнейшие частота и формат отсчёта среди входов."""
    rate = max(sound.tracks[0].sample_rate for sound in sounds)
    sample_format = max((sound.tracks[0].sample_format for sound in sounds), key=_QUALITY.index)
    return rate, sample_format


def conformed(sound, rate, sample_format):
    def one(track):
        if track.sample_format != sample_format:
            track = microaudio.convert(track, sample_format)
        if track.sample_rate != rate:
            track = microaudio.resample(track, rate)
        return track
    return map_tracks(sound, one)


class ConcatSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sounds = raws(input)
        rate, sample_format = common_shape(sounds)
        channels = max(len(sound.tracks) for sound in sounds)
        ready = []
        for sound in sounds:
            sound = conformed(sound, rate, sample_format)
            if len(sound.tracks) < channels:
                sound = microaudio.remix_channels(sound, 'stereo') if channels == 2 else sound
            if len(sound.tracks) != channels:
                raise ValueError(f'concat: inputs with {len(sound.tracks)} and {channels} channels cannot be joined')
            ready.append(sound)
        gap = parameters['gap_ms']
        items = []
        for index, sound in enumerate(ready):
            if index and gap > 0:
                sound = microaudio.pad(sound, gap, 0, units='ms')
            items.append(sound)
        return pcm.to_chunk(microaudio.concat(items))


class MergeSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        sounds = raws(input)
        rate, sample_format = common_shape(sounds)
        tracks = []
        for sound in sounds:
            tracks.extend(conformed(sound, rate, sample_format).tracks)
        roles = ('left', 'right') if len(tracks) == 2 else tuple(f'channel_{index + 1}' for index in range(len(tracks)))
        for track, role in zip(tracks, roles if len(tracks) > 1 else ()):
            track.channel_role = role
        extra = edited_timeline(sounds[0].extra) if len(sounds) > 1 else dict(sounds[0].extra)
        return pcm.to_chunk(microaudio.Sound(tracks, extra=extra))


# --- генератор ---

class ToneSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        wave, frequency, seconds = input['wave'], float(input['frequency']), float(input['seconds'])
        rate = int(input.get('sample_rate') or 48000)
        if wave not in WAVES:
            raise ValueError(f'wave is one of {", ".join(WAVES)}, got {wave!r}')
        if not 0 < frequency < rate / 2:
            raise ValueError(f'frequency must be between 0 and {rate / 2:g} Hz for {rate} Hz, got {frequency:g}')
        if seconds <= 0:
            raise ValueError(f'seconds must be positive, got {seconds:g}')
        amplitude = microaudio.db_to_amplitude(float(input.get('db', -6.0)))
        track = microaudio.synth(_LIB_WAVE[wave], frequency, max(1, round(seconds * rate)), rate, 'f32', amplitude)
        return pcm.to_chunk(microaudio.Sound([track]))


TONE_SCHEMA = Schema((Field('wave', 'str'), Field('frequency', 'float'), Field('seconds', 'float'),
                      Field('db', 'float', default=-6.0), Field('sample_rate', 'int', default=48000)))


def effectors(settings):
    """Паспорта: обработчики → генератор."""
    common = dict(types=formats.PCM_HINTS, execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION,
                  cost=PYTHON_COST)
    limits, silence = settings.limits_audio, settings.silence
    return [
        Processor(name='processor_audio_fit', session=FitSession, lossy=True,
                  parameters=(Field('max_duration_sec', 'int', default=limits.max_duration_sec),
                              Field('sample_rates', 'list', default=list(limits.sample_rates)),
                              Field('max_channels', 'int', default=limits.max_channels),
                              Field('max_bytes', 'int', default=limits.max_bytes)), **common),
        Processor(name='processor_audio_strip_silence', session=StripSilenceSession, lossy=True,
                  parameters=(Field('threshold_db', 'float', default=silence.threshold_db),
                              Field('min_seconds', 'float', default=silence.min_seconds)), **common),
        Processor(name='processor_audio_apply', session=ApplySession, lossy=True,
                  parameters=(Field('steps', 'list', default=[]),), **common),
        Processor(name='processor_audio_concat', session=ConcatSession, lossy=False,
                  parameters=(Field('gap_ms', 'float', default=0.0),), **common),
        Processor(name='processor_audio_merge', session=MergeSession, lossy=False, **common),
        Generator(name='generator_audio_tone', session=ToneSession, output_types=('audio/pcm_f32',),
                  input_schema=TONE_SCHEMA, execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION,
                  cost=PYTHON_COST),
    ]
