# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о свойствах звука (арх §11): комбинаторы «для показателя верно вложенное» и пределы модели.

Сведения (частота, формат отсчёта, число дорожек, длительность) — синхронно: у сырья из меты `video_audio.pcm`, у
закодированного — по шапке (длительность сжатого по кадрам — оценка по доле шапки в весе файла). Показатели по
отсчётам (пик, частоты, тишина, дорожки) — асинхронно, анализаторами модуля в пуле (те же, что у тулов, — одна
реализация); закодированный звук для них декодируется сам, если это разрешает `[assertions].auto_decode`."""
import math
import struct

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.multimodal import EffectorInputError
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.video_audio import formats, pcm, state
from modules.video_audio.assertions.common import RAW, chunks_of, not_a_chunk, per_chunk, prose, recognized
from modules.video_audio.effectors import spectrogram_axes
from modules.video_audio.effectors.common import head_of
from modules.video_audio.lib import microaudio

P = AssertionParameter
INNER = P('inner', 'assertion')
MEASURES = ('track_count', 'sample_rate', 'sample_format', 'duration')


class AudioAssertionError(ValueError):
    """Утверждение о звуке нельзя проверить: не звук, или закодированный звук нельзя декодировать по настройке."""


def details(chunk):
    """Сведения звука синхронно: `{track_count, sample_rate, sample_format, duration_ms}`."""
    fmt = recognized(chunk)
    if fmt == RAW:
        meta = pcm.info(chunk)
        return {'track_count': len(meta['tracks']), 'sample_rate': meta['sample_rate_hz'],
                'sample_format': meta['sample_format'], 'duration_ms': meta['duration_ms']}
    if fmt is None or not fmt.hint.startswith('audio/'):
        raise AudioAssertionError(f'{chunk.visible_name} is not audio')
    head = head_of(chunk)
    probed = microaudio.probe(head)
    seconds = formats.audio_duration_s(head, chunk.size) or 0.0
    return {'track_count': probed.track_count, 'sample_rate': probed.sample_rate,
            'sample_format': probed.sample_format, 'duration_ms': seconds * 1000.0}


def _value(chunk, measure):
    found = details(chunk)
    return found['duration_ms'] if measure == 'duration' else found[measure]


def _measure(measure):
    def body(argument, inner, ctx=None):
        chunks = chunks_of(argument)
        if chunks is None:
            return not_a_chunk(argument, ctx)
        for chunk in chunks:
            result = yield inner(_value(chunk, measure))
            if result is not True:
                return result
        return True
    body.__name__ = f'{measure}_body'
    return body


# --- по отсчётам: анализаторы модуля ---

async def _decodable(chunk):
    """Закодированный звук можно декодировать по `[assertions].auto_decode`; сырьё — всегда. Шапка читается
    асинхронно: тело чанка к этому времени может быть и холодным."""
    if formats.is_pcm_hint(chunk.type_hint):
        return True
    allowed = state.SETTINGS.assertions.auto_decode
    if allowed is True:
        return True
    if allowed is False:
        return False
    fmt = formats.audio_format(bytes(await chunk.read_async(0, min(chunk.size, formats.HEAD))))
    return fmt is not None and (fmt.name in allowed or fmt.extensions[0] in allowed)


async def analyze(chunk, name, parameters=None):
    """Структура анализатора модуля по чанку звука (в пуле воркеров)."""
    if not await _decodable(chunk):
        raise AudioAssertionError(f'{chunk.visible_name}: encoded audio is not decoded automatically '
                                  f'([assertions].auto_decode of the video_audio module)')
    effector = state.CTX.kernel_get_effector_atomic(name)
    return await effector.invoke_async(chunk, parameters or {})


def _by_analyzer(name, pick, parameters_of=lambda params: {}):
    """Комбинатор «для показателя по отсчётам верно вложенное»: значение — `pick(структура)` анализатора `name`."""
    def body(argument, inner, ctx=None, **params):
        chunks = chunks_of(argument)
        if chunks is None:
            return not_a_chunk(argument, ctx)
        for chunk in chunks:
            async def get(chunk=chunk):
                return pick(await analyze(chunk, name, parameters_of(params)))
            value = yield fetch(lambda: NOT_READY, get, name)
            result = yield inner(value)
            if result is not True:
                return result
        return True
    body.__name__ = f'{name}_body'
    return body


def _silence_seconds(structure):
    return sum(s['end_s'] - s['start_s'] for s in structure['segments'] if s['is_silent'])


def _tracks(mode):
    """Для не менее N / не более N / всех дорожек верно вложенное; значение дорожки — словарь
    `{index, role, sample_rate, sample_format, duration_ms, peak_db, mean_db}`."""
    def body(argument, inner, n=1, ctx=None):
        chunks = chunks_of(argument)
        if chunks is None:
            return not_a_chunk(argument, ctx)
        for chunk in chunks:
            async def get(chunk=chunk):
                return (await analyze(chunk, 'analyzer_audio_tracks'))['tracks']
            tracks = yield fetch(lambda: NOT_READY, get, 'analyzer_audio_tracks')
            passed = 0
            for track in tracks:
                if (yield inner(track)) is True:
                    passed += 1
            total = len(tracks)
            ok = {'at_least': passed >= n, 'at_most': passed <= n, 'all': passed == total}[mode]
            if not ok:
                need_ru = {'at_least': f'не менее {n}', 'at_most': f'не более {n}', 'all': 'все'}[mode]
                need_en = {'at_least': f'at least {n}', 'at_most': f'at most {n}', 'all': 'all'}[mode]
                return fail(ctx, f'{chunk.visible_name}: условие верно для {passed} дорожек из {total}, нужно {need_ru}',
                            f'{chunk.visible_name}: the condition holds for {passed} of {total} tracks, '
                            f'{need_en} required')
        return True
    body.__name__ = f'tracks_{mode}'
    return body


# --- пределы модели (над словарём политики инференса) ---

LIMIT_KEYS = ('max_duration_sec', 'sample_rates', 'max_channels', 'max_bytes')


def model_limits(policy):
    """Пределы звука текущей модели: `model.limits.audio` словаря политики, недостающее — `[limits_audio]` модуля
    (арх §6, §13: ключи раздела — наши, инференс передаёт их конвертом)."""
    defaults = state.SETTINGS.limits_audio
    model = policy.get('model') if isinstance(policy.get('model'), dict) else {}
    limits = model.get('limits') if isinstance(model.get('limits'), dict) else {}
    given = limits.get('audio') if isinstance(limits.get('audio'), dict) else {}
    made = {}
    for key in LIMIT_KEYS:
        value = given.get(key)
        if key == 'sample_rates':
            made[key] = [int(v) for v in value] if isinstance(value, (list, tuple)) else list(defaults.sample_rates)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            made[key] = int(value)
        else:
            made[key] = getattr(defaults, key)
    return made


async def _file_duration_ms(chunk, hint):
    ctx = state.CTX
    if chunk.type_hint != hint:
        chunk = ctx.kernel_copy_chunk_atomic(chunk, type_hint=hint)
    try:
        return (await ctx.kernel_get_effector_atomic('analyzer_audio_duration_ms').invoke_async(chunk))['value']
    except EffectorInputError:
        return None


def _check_model_limits(argument, ctx, native):
    if not isinstance(argument, dict) or argument.get('chunk') is None:
        return fail(ctx, 'нужен словарь политики с чанком', 'a policy dictionary with a chunk is required')
    chunk = argument['chunk']
    if chunks_of(chunk) is None:
        return not_a_chunk(chunk, ctx)
    limits = model_limits(argument)
    try:
        fmt = recognized(chunk)
        found = details(chunk)
        weight = pcm.raw_bytes(pcm.info(chunk)) if fmt == RAW else chunk.size
    except (AudioAssertionError, microaudio.AudioError, pcm.PcmError):
        return fail(ctx, f'{chunk.visible_name}: не удалось прочитать параметры звука',
                    f'{chunk.visible_name}: the audio properties could not be read')
    if limits['sample_rates'] and found['sample_rate'] not in limits['sample_rates']:
        return fail(ctx, f'{chunk.visible_name}: частота {found["sample_rate"]} Гц не из тех, что ест модель',
                    f'{chunk.visible_name}: the sample rate {found["sample_rate"]} Hz is not one the model takes')
    if limits['max_channels'] > 0 and found['track_count'] > limits['max_channels']:
        return fail(ctx, f'{chunk.visible_name}: каналов {found["track_count"]}, модель берёт не больше '
                         f'{limits["max_channels"]}',
                    f'{chunk.visible_name}: {found["track_count"]} channels, the model takes at most '
                    f'{limits["max_channels"]}')
    if limits['max_bytes'] > 0 and weight > limits['max_bytes']:
        return fail(ctx, f'{chunk.visible_name}: вес {weight} байт больше предела модели {limits["max_bytes"]}',
                    f'{chunk.visible_name}: the weight {weight} bytes is over the model limit {limits["max_bytes"]}')
    if limits['max_duration_sec'] > 0:
        duration = found['duration_ms']
        if native and fmt != RAW and fmt.name in ('mp3', 'aac', 'ogg') and chunk.size > formats.HEAD:
            duration = yield fetch(lambda: NOT_READY, lambda: _file_duration_ms(chunk, fmt.hint),
                                   'analyzer_audio_duration_ms')
        if not duration:
            return fail(ctx, f'{chunk.visible_name}: невозможно определить длительность звука',
                        f'{chunk.visible_name}: the audio duration cannot be determined')
        seconds = duration / 1000.0
        if seconds > limits['max_duration_sec']:
            return fail(ctx, f'{chunk.visible_name}: длительность {seconds:.1f} с больше предела модели '
                             f'{limits["max_duration_sec"]} с',
                        f'{chunk.visible_name}: the duration {seconds:.1f} s is over the model limit '
                             f'{limits["max_duration_sec"]} s')
    return True


def within_model_limits(argument, ctx=None):
    """Быстрая проверка по шапке или мете PCM, в том числе для доводчика сырья."""
    return (yield from _check_model_limits(argument, ctx, native=False))


def within_native_limits(argument, ctx=None):
    """Для нативной доставки вместо оценки по доле шапки проверяет длительность самого файла."""
    return (yield from _check_model_limits(argument, ctx, native=True))


def _spectrogram_layout(chunk):
    if not isinstance(chunk, BinaryChunk) or not formats.is_pcm_hint(chunk.type_hint):
        return None, 0
    try:
        info = pcm.info(chunk)
    except pcm.PcmError:
        return None, 0
    channels = len(info['tracks'])
    if not channels or info['duration_ms'] <= 0:
        return None, 0
    pixels = state.SETTINGS.spectrogram.canvas_pixels
    if pixels < 2048:
        return None, 0
    return spectrogram_axes.layout(*spectrogram_axes.canvas(pixels), pixels, channels), channels


def _image_limits(argument):
    model = argument.get('model', {})
    limits = model.get('limits', {}) if isinstance(model, dict) else {}
    image = limits.get('image', {}) if isinstance(limits, dict) else {}
    if not isinstance(image, dict):
        return 0, 0, 0
    values = (image.get(key) for key in ('max_side', 'max_pixels', 'max_bytes'))
    return tuple(int(value) if type(value) in (int, float) and 0 < value < math.inf else 0 for value in values)


def spectrogram_can_render(argument, ctx=None):
    if not isinstance(argument, dict):
        return fail(ctx, 'нужен словарь политики', 'a policy dictionary is required')
    if state.CTX.kernel_get_effector_atomic('encoder_image_png') is None:
        return fail(ctx, 'нет кодировщика PNG', 'the PNG encoder is unavailable')
    plan, channels = _spectrogram_layout(argument.get('chunk'))
    if plan is None:
        return fail(ctx, 'нужен непустой PCM', 'non-empty PCM is required')
    side, pixels, size = _image_limits(argument)
    area = plan.width * plan.height
    long_side = max(plan.width, plan.height)
    scale = min(side / long_side if 0 < side < long_side else 1.0,
                math.sqrt(pixels / area) if 0 < pixels < area else 1.0,
                math.sqrt(size / (area * 4)) if 0 < size < area * 4 else 1.0)
    if plan.readable_at(int(plan.width * scale), int(plan.height * scale), channels):
        return True
    return fail(ctx, 'пределы изображения слишком малы для шкал', 'the image limits are too small for labelled axes')


def spectrogram_png_readable(argument, ctx=None):
    if not isinstance(argument, dict):
        return fail(ctx, 'нужен словарь политики', 'a policy dictionary is required')
    plan, channels = _spectrogram_layout(argument.get('branch_input'))
    png = argument.get('chunk')
    if plan is not None and isinstance(png, BinaryChunk) and png.size >= 33:
        header = png.try_read(0, 24)
        if header is not None and bytes(header[:16]) == b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR':
            width, height = struct.unpack_from('>II', header, 16)
            side, pixels, size = _image_limits(argument)
            if (plan.readable_at(width, height, channels) and (not side or max(width, height) <= side)
                    and (not pixels or width * height <= pixels) and (not size or png.size <= size)):
                return True
    return fail(ctx, 'итоговый PNG не сохраняет читаемые шкалы в пределах модели',
                'the final PNG cannot deliver readable axes within the model limits')


def within_limits(argument, max_seconds, max_bytes, max_flac_bytes, max_lossy_bytes, ctx=None):
    """Звук в пределах тула (одно утверждение вместо дерева примитивов в каждом праве; трасса coral 12.11): бинарный,
    от 1 до `max_bytes` байт, звук (сигнатура или сырьё с метой), и хотя бы одно из трёх: длительность по шапке — до
    `max_seconds`; FLAC весом до `max_flac_bytes`; сжатый с потерями весом до `max_lossy_bytes`. Ветки веса нужны там,
    где длительность синхронно по шапке не узнать (обложка в ID3 у mp3, длинные метаданные FLAC), но, как и в прежнем
    дереве, действуют всегда: смысл — ровно дерева генератора прав (`tools/rights_trees/video_audio.py::_audio_one`,
    `bool.at_least_n` из трёх веток), сведения — те же (`details`, `recognized`)."""
    def test(chunk):
        name = chunk.visible_name
        if isinstance(chunk, TextChunk) or not 1 <= chunk.size <= max_bytes:
            size = 0 if isinstance(chunk, TextChunk) else chunk.size
            return fail(ctx, f'{name}: нужен бинарный чанк от 1 до {max_bytes} байт, а не {size}',
                        f'{name}: a binary chunk of 1 to {max_bytes} bytes is needed, not {size}')
        fmt = recognized(chunk)
        if not (fmt == RAW or fmt is not None and fmt.hint.startswith('audio/')):
            return fail(ctx, f'{name} — не звук', f'{name} is not audio')
        try:
            duration_ms = details(chunk)['duration_ms']
        except (AudioAssertionError, microaudio.AudioError):
            duration_ms = None                          # по шапке не узнать — решают ветки веса
        if duration_ms is not None and duration_ms <= max_seconds * 1000:
            return True
        if fmt != RAW and fmt.name == 'flac' and chunk.size <= max_flac_bytes:
            return True
        if fmt != RAW and fmt.lossy and chunk.size <= max_lossy_bytes:
            return True
        if duration_ms is None:
            return fail(ctx, f'{name}: длительность по шапке не узнать, а вес {chunk.size} байт больше предела формата',
                        f'{name}: the length is not in the header and the weight {chunk.size} bytes is over the '
                        f'format limit')
        return fail(ctx, f'{name}: длительность {duration_ms / 1000:g} с больше {max_seconds} с',
                    f'{name}: the length {duration_ms / 1000:g} s is over {max_seconds} s')
    return per_chunk(argument, ctx, test)


def _composite(name, body, schema, ru, en, description, awaits):
    return dict(name=name, body=body, schema=schema, sync_allowed=not awaits, awaits=awaits, description=description,
                prose=prose(ru, en))


def assertions():
    """Описания регистраций (арх §11): сведения → по отсчётам → пределы модели."""
    made = []
    for measure, ru, en, about in (
            ('track_count', 'для числа дорожек звука верно: {inner}', 'for the track count of the audio: {inner}', 'число дорожек'),
            ('sample_rate', 'для частоты звука (Гц) верно: {inner}', 'for the sample rate of the audio (Hz): {inner}',
             'частота дискретизации, Гц'),
            ('sample_format', 'для формата отсчёта звука верно: {inner}', 'for the sample format of the audio: {inner}',
             'формат отсчёта: u8, s16, s24, s32, f32, f64'),
            ('duration', 'для длительности звука (мс) верно: {inner}', 'for the duration of the audio (ms): {inner}',
             'длительность, мс; у сжатого по кадрам — оценка по шапке')):
        made.append(_composite(f'audio.{measure}', _measure(measure), (INNER,), ru, en,
                               f'для показателя звука «{about}» верно вложенное', awaits=False))
    n = P('n', 'int', 1)
    made += [
        _composite('audio.tracks_at_least', _tracks('at_least'), (INNER, n),
                   'хотя бы для {n} дорожек звука верно: {inner}', 'for at least {n} tracks of the audio: {inner}',
                   'для не менее N дорожек верно вложенное (значение дорожки — словарь index, role, sample_rate, '
                   'sample_format, duration_ms, peak_db, mean_db)', awaits=True),
        _composite('audio.tracks_at_most', _tracks('at_most'), (INNER, P('n', 'int', 0)),
                   'не более чем для {n} дорожек звука верно: {inner}', 'for at most {n} tracks of the audio: {inner}',
                   'для не более N дорожек верно вложенное', awaits=True),
        _composite('audio.tracks_all', _tracks('all'), (INNER,),
                   'для всех дорожек звука верно: {inner}', 'for every track of the audio: {inner}',
                   'для всех дорожек верно вложенное', awaits=True),
        _composite('audio.peak_db', _by_analyzer('analyzer_audio_peak_db', lambda s: s['value']), (INNER,),
                   'для пика звука (дБ) верно: {inner}', 'for the peak of the audio (dB): {inner}',
                   'для пика всех дорожек (дБ полной шкалы) верно вложенное', awaits=True),
        _composite('audio.band_peak_db',
                   _by_analyzer('analyzer_audio_band_peak_db', lambda s: s['value'],
                                lambda p: {'frequency': float(p['frequency']), 'q': float(p['q'])}),
                   (P('frequency', 'number'), P('q', 'number', 1.0), INNER),
                   'для пик-эквивалента сигнала в полосе {frequency} Гц (дБFS) верно: {inner}',
                   'for the sine peak equivalent around {frequency} Hz (dBFS): {inner}',
                   'максимум по дорожкам RMS × √2 после полосового биквада с добротностью q', awaits=True),
        _composite('audio.dominant_frequency',
                   _by_analyzer('analyzer_audio_dominant_frequency', lambda s: s['value'],
                                lambda p: {'track': int(p.get('track', -1))}),
                   (P('track', 'int', -1), INNER),
                   'для доминирующей частоты звука (Гц) верно: {inner}', 'for the dominant frequency of the audio (Hz): {inner}',
                   'для доминирующей частоты дорожки (−1 — смесь всех) верно вложенное', awaits=True),
        _composite('audio.silence_seconds',
                   _by_analyzer('analyzer_audio_silence_segments', _silence_seconds,
                                lambda p: {'threshold_db': float(p.get('threshold_db',
                                                                       state.SETTINGS.silence.threshold_db)),
                                           'min_seconds': 0.0}),
                   (P('threshold_db', 'number', -45.0), INNER),
                   'для тишины в звуке (с) верно: {inner}', 'for the silence in the audio (s): {inner}',
                   'для суммарной тишины (секунды, тише порога) верно вложенное', awaits=True),
        dict(name='audio.within_limits', body=within_limits,
             schema=(P('max_seconds', 'number'), P('max_bytes', 'int'), P('max_flac_bytes', 'int'),
                     P('max_lossy_bytes', 'int')), sync_allowed=True,
             description='звук в пределах тула: вес от 1 до max_bytes, длительность по шапке до max_seconds; не узнать '
                         'длительность — вес FLAC до max_flac_bytes, сжатого с потерями до max_lossy_bytes',
             prose=prose('звук: до {max_bytes} байт и до {max_seconds} с (если длительность не в шапке — FLAC до '
                         '{max_flac_bytes} байт, с потерями до {max_lossy_bytes} байт)',
                         'audio: up to {max_bytes} bytes and {max_seconds} s long (if the length is not in the header: '
                         'FLAC up to {max_flac_bytes} bytes, lossy up to {max_lossy_bytes} bytes)')),
        dict(name='audio.within_model_limits', body=within_model_limits, schema=(), sync_allowed=True,
             description='над словарём политики инференса: длительность, частота, каналы и вес (у сырья — вес сырья) '
                         'в пределах model.limits.audio (пусто — умолчания [limits_audio])',
             prose=prose('звук в пределах модели', 'the audio is within the model limits')),
        _composite('audio.within_native_limits', within_native_limits, (),
                   'звук в пределах модели для нативной доставки',
                   'the audio is within the model limits for native delivery',
                   'пределы нативного звука над словарём политики, с измерением длительности файла при необходимости',
                   awaits=True),
        dict(name='audio.spectrogram_can_render', body=spectrogram_can_render, schema=(), sync_allowed=True,
             description='масштаб графика по PCM и пределам изображения, наличие кодировщика PNG',
             prose=prose('можно построить читаемую спектрограмму', 'a readable spectrogram can be rendered')),
        dict(name='audio.spectrogram_png_readable', body=spectrogram_png_readable, schema=(), sync_allowed=True,
             description='читаемость и пределы PNG по фактическому размеру и входному PCM ветки',
             prose=prose('шкалы спектрограммы читаемы в итоговом PNG', 'the final PNG has readable spectrogram axes')),
    ]
    return made
