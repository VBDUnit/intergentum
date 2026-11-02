# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о свойствах звука (арх §11): комбинаторы «для показателя верно вложенное» и пределы модели.

Сведения (частота, формат отсчёта, число дорожек, длительность) — синхронно: у сырья из меты `video_audio.pcm`, у
закодированного — по шапке (длительность сжатого по кадрам — оценка по доле шапки в весе файла). Показатели по
отсчётам (пик, частоты, тишина, дорожки) — асинхронно, анализаторами модуля в пуле (те же, что у тулов, — одна
реализация); закодированный звук для них декодируется сам, если это разрешает `[assertions].auto_decode`."""
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.video_audio import formats, pcm, state
from modules.video_audio.assertions.common import RAW, chunks_of, not_a_chunk, prose, recognized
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


def within_model_limits(argument, ctx=None):
    """Звук в пределах модели (арх §11): длительность, частота (из списка), каналы, вес — у сырья вес сырья, у
    закодированного размер файла; предел 0 (или пустой список частот) — без предела. Формат не проверяет — это дело
    стокового финала инференса."""
    if not isinstance(argument, dict) or argument.get('chunk') is None:
        return fail(ctx, 'нужен словарь политики с чанком', 'a policy dictionary with a chunk is required')
    chunk = argument['chunk']
    if chunks_of(chunk) is None:
        return not_a_chunk(chunk, ctx)
    limits = model_limits(argument)
    found = details(chunk)
    raw = recognized(chunk) == RAW
    weight = pcm.raw_bytes(pcm.info(chunk)) if raw else chunk.size
    seconds = found['duration_ms'] / 1000.0
    if limits['max_duration_sec'] > 0 and seconds > limits['max_duration_sec']:
        return fail(ctx, f'{chunk.visible_name}: длительность {seconds:.1f} с больше предела модели '
                         f'{limits["max_duration_sec"]} с',
                    f'{chunk.visible_name}: the duration {seconds:.1f} s is over the model limit '
                    f'{limits["max_duration_sec"]} s')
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
    return True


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
                   'для пика частоты {frequency} Гц в звуке (дБ) верно: {inner}',
                   'for the peak of {frequency} Hz in the audio (dB): {inner}',
                   'для пика частоты (биквадратный фильтр с добротностью q) всех дорожек верно вложенное', awaits=True),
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
        dict(name='audio.within_model_limits', body=within_model_limits, schema=(), sync_allowed=True,
             description='над словарём политики инференса: длительность, частота, каналы и вес (у сырья — вес сырья) '
                         'в пределах model.limits.audio (пусто — умолчания [limits_audio])',
             prose=prose('звук в пределах модели', 'the audio is within the model limits')),
    ]
    return made
