# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы звука (арх §7.1): сведения, правка (фрагмент, громкость, фильтр, тишина, конвертация, склейка, сложение),
анализ (тишина, спектр, DTMF), спектрограмма, генератор тона. Каждый — плоская ручка над эффекторами модуля;
снапшот-контракт у всех — «рестарт» (читают вход, кладут новый чанк, мира сверх результата не меняют)."""
from kernel.tools import ToolArgument
from modules.video_audio import pcm, texts
from modules.video_audio.limits import BANDS_PER_OCTAVE, PROFILES
from modules.video_audio.tools.common import (GROUP_AUDIO, TIMEOUT_AUDIO, TIMEOUT_INFO, Refusal, apply, audio_kind,
                                              clock, deliver, audio_window, descriptor, invoke, encode, flag, fragment,
                                              milliseconds, number, png_or_raw, raw_of, refusing, source, sources,
                                              text, typed)

AUDIO = ToolArgument('audio', 'chunks', text('одно вложение звука; либо path', 'one audio attachment; or path'),
                     optional=True)
AUDIOS = ToolArgument('audio', 'chunks', text('два и больше вложений звука, по порядку; либо path',
                                              'two or more audio attachments, in order; or path'), optional=True)
PATH = ToolArgument('path', 'text', text('путь к звуковому файлу вместо вложения',
                                         'a path to an audio file instead of an attachment'), optional=True, default='')
PATHS = ToolArgument('path', 'text', text('пути к звуковым файлам вместо вложений, по одному на строку',
                                          'paths to audio files instead of attachments, one per line'),
                     optional=True, default='')
DEST = ToolArgument('dest', 'text', text('записать результат в этот файл; пусто — вложением',
                                         'write the result to this file; empty — as an attachment'),
                    optional=True, default='')
#: Тулы, которые отдают звук или картинку, — у них есть `dest`.
_WRITERS = ('audio_keep_fragment', 'audio_delete_fragment', 'audio_convert', 'audio_concat', 'audio_merge',
            'audio_gain', 'audio_filter', 'audio_strip_silence', 'audio_spectrogram', 'audio_generate')
FILTERS = ('lowpass', 'highpass', 'bandpass', 'notch', 'eq')
WAVES = ('sine', 'square', 'triangle', 'sawtooth')


def _optional(name, ru, en, default=''):
    return ToolArgument(name, 'text', text(ru, en), optional=True, default=default)


_ms = milliseconds
_fragment = fragment


async def _input(chunks, path):
    chunk = await source(chunks, path, 'audio')
    await audio_kind(chunk)
    return chunk


# --- сведения и анализ ---

@refusing
async def audio_info(audio=None, path=''):
    chunk = await _input(audio, path)
    fmt = await audio_kind(chunk)
    found = await invoke('analyzer_audio_info', chunk if fmt == 'raw' else typed(chunk, fmt))
    return texts.text('audio_info', format=f'{found["format"]} ({found["subtype"]})' if found['subtype'] else
                      found['format'], duration=clock(found['duration_ms'] / 1000.0), rate=found['sample_rate'],
                      channels=found['track_count'], sample_format=found['sample_format'],
                      bitrate=round(found['bitrate_kbps']), peak=round(found['peak_db'], 1),
                      mean=round(found['mean_db'], 1), silence=round(found['silence_ratio'] * 100, 1))


def _silence_parameters(threshold_db, min_seconds):
    return {'threshold_db': number(threshold_db, 'threshold_db', -90, 0),
            'min_seconds': number(min_seconds, 'min_seconds', 0.05, 10)}


@refusing
async def audio_silence(threshold_db, min_seconds, audio=None, path=''):
    raw, _ = await raw_of(await _input(audio, path))
    found = await invoke('analyzer_audio_silence_segments',
        raw, _silence_parameters(threshold_db, min_seconds))
    return '\n'.join(texts.text('silence_line', start=clock(s['start_s']), end=clock(s['end_s']),
                                kind=texts.text('silence' if s['is_silent'] else 'sound'))
                     for s in found['segments'])


@refusing
async def audio_spectrum(audio=None, path='', **span):
    fragment = _fragment(span.get('from'), span.get('to'))
    raw, _ = await audio_window(await _input(audio, path), fragment)
    found = await invoke('analyzer_audio_spectrum', raw)
    dominant = found['dominant_hz']
    lines = [texts.text('spectrum_head', dominant=round(dominant, 1)) if dominant else texts.text('spectrum_no_dominant')]
    lines += [f'{hz:g}: {db:g}' for hz, db in found['pairs']]
    return '\n'.join(lines)


@refusing
async def audio_dtmf(audio=None, path=''):
    raw, _ = await raw_of(await _input(audio, path))
    found = await invoke('analyzer_audio_dtmf', raw)
    if not found['tones']:
        return texts.text('no_dtmf')
    return '\n'.join(f'{clock(tone["start_s"])} – {clock(tone["end_s"])}: {tone["symbol"]}' for tone in found['tones'])


def _text_view(musical, profile, bands_per_octave, pitch_events):
    """Ручки текстовой спектрограммы (microaudio 1.3.0) → параметры `converter_audio_spectrogram_text`."""
    profile = (profile or 'auto').strip()
    if profile not in PROFILES:
        raise ValueError(f'profile: {", ".join(PROFILES)}, got {profile!r}')
    low, high = BANDS_PER_OCTAVE
    bands = number(bands_per_octave, 'bands_per_octave', low, high, default=0)
    if bands != int(bands):
        raise ValueError(f'bands_per_octave: a whole number {low}..{high}, got {bands_per_octave!r}')
    return {'musical': flag(musical, 'musical'), 'profile': profile, 'bands_per_octave': int(bands),
            'pitch_events': flag(pitch_events, 'pitch_events')}


@refusing
async def audio_spectrogram(musical, profile, bands_per_octave, pitch_events, audio=None, path='', dest='', axes='true',
                            **span):
    kind = span.get('as') or 'png'
    if kind not in ('png', 'text'):
        raise ValueError(f'as: png or text, got {kind!r}')
    view = _text_view(musical, profile, bands_per_octave, pitch_events)
    draw_axes = flag(axes, 'axes', default=True)
    fragment = _fragment(span.get('from'), span.get('to'))
    raw, _ = await audio_window(await _input(audio, path), fragment)
    if kind == 'text':
        made = await invoke('converter_audio_spectrogram_text', raw, view)
        if pcm.info(raw).get('time_basis') == 'video':
            return f'{texts.text("attached_video_time")}\n\n{made.text}'
        return made.text
    image = await invoke('converter_audio_spectrogram', raw, {'axes': draw_axes})
    return await deliver(await png_or_raw(image), dest)


# --- правка ---

@refusing
async def audio_keep_fragment(audio=None, path='', dest='', **span):
    fragment = _fragment(span.get('from'), span.get('to'))
    raw, fmt = await audio_window(await _input(audio, path), fragment)
    return await deliver(await encode(raw, fmt), dest)


@refusing
async def audio_delete_fragment(length, audio=None, path='', dest='', **span):
    start = _ms(span.get('from'), 'from')
    if start is None:
        raise ValueError('from is required')
    end, size = _ms(span.get('to'), 'to'), _ms(length, 'length')
    if (end is None) == (size is None):
        raise Refusal(texts.text('to_or_length'))
    end = end if end is not None else start + size
    if end <= start:
        raise ValueError('the piece to delete must have a positive length')
    return await deliver(await apply(await _input(audio, path), [{'op': 'delete', 'from_ms': start, 'to_ms': end}]), dest)


@refusing
async def audio_gain(db, audio=None, path='', dest=''):
    return await deliver(await apply(await _input(audio, path), [{'op': 'gain', 'db': number(db, 'db', -60, 30)}]), dest)


def _eq_bands(frequency):
    bands = []
    for item in (frequency or '').split(','):
        if not item.strip():
            continue
        hz, _, gain = item.partition(':')
        bands.append(['peak', number(hz, 'frequency', 1), 1.0, number(gain or '0', 'gain', -40, 40)])
    if not bands:
        raise ValueError('eq needs frequency as "Hz:dB" pairs separated by commas')
    return bands


@refusing
async def audio_filter(kind, frequency, q, audio=None, path='', dest=''):
    if kind not in FILTERS:
        raise ValueError(f'kind: {", ".join(FILTERS)}, got {kind!r}')
    if kind == 'eq':
        step = {'op': 'equalizer', 'bands': _eq_bands(frequency)}
    else:
        step = {'op': 'biquad', 'kind': kind, 'frequency': number(frequency, 'frequency', 1),
                'q': number(q, 'q', 0.1, 100, default=0.7071067811865476)}
    return await deliver(await apply(await _input(audio, path), [step]), dest)


@refusing
async def audio_strip_silence(threshold_db, min_seconds, audio=None, path='', dest=''):
    chunk = await _input(audio, path)
    raw, fmt = await raw_of(chunk)
    made = await invoke('processor_audio_strip_silence',
        raw, _silence_parameters(threshold_db, min_seconds))
    if pcm.info(made)['duration_ms'] <= 0:
        raise Refusal(texts.text('empty_result'))
    return await deliver(await encode(made, fmt), dest)


@refusing
async def audio_convert(format, sample_rate, channels, bitrate, audio=None, path='', dest=''):
    if format not in ('wav', 'mp3'):
        raise ValueError(f'format: wav or mp3, got {format!r}')
    raw, _ = await raw_of(await _input(audio, path))
    steps = []
    if (channels or '').strip():
        count = int(number(channels, 'channels', 1, 8))
        if count > 2:
            raise ValueError('channels: the library remixes to 1 (mono) or 2 (stereo)')
        steps.append({'op': 'remix', 'layout': 'mono' if count == 1 else 'stereo'})
    if (sample_rate or '').strip():
        steps.append({'op': 'resample', 'sample_rate': int(number(sample_rate, 'sample_rate', 8000, 192000))})
    if steps:
        raw = await invoke('processor_audio_apply', raw, {'steps': steps})
    target = 'mpeg' if format == 'mp3' else 'wav'
    parameters = {'bitrate': int(number(bitrate, 'bitrate', 32, 320))} if target == 'mpeg' and (bitrate or '').strip() \
        else None
    return await deliver(await encode(raw, None, target, parameters), dest)


async def _raws(chunks, path):
    made, first = [], None
    for chunk in await sources(chunks, path, 'audio'):
        raw, fmt = await raw_of(chunk)
        first = first or fmt
        made.append(raw)
    return made, first


@refusing
async def audio_concat(gap, audio=None, path='', dest=''):
    raws, fmt = await _raws(audio, path)
    made = await invoke('processor_audio_concat', raws, {'gap_ms': _ms(gap, 'gap', 0.0)})
    return await deliver(await encode(made, fmt), dest)


@refusing
async def audio_merge(audio=None, path='', dest=''):
    raws, fmt = await _raws(audio, path)
    return await deliver(await encode(await invoke('processor_audio_merge', raws), fmt), dest)


@refusing
async def audio_generate(wave, frequency, seconds, db, dest=''):
    if wave not in WAVES:
        raise ValueError(f'wave: {", ".join(WAVES)}, got {wave!r}')
    tone = await invoke('generator_audio_tone', {
        'wave': wave, 'frequency': number(frequency, 'frequency', 1, 24000),
        'seconds': number(seconds, 'seconds', 0.01, 600), 'db': number(db, 'db', -60, 0, default=-6.0),
        'sample_rate': 48000})
    return await deliver(await encode(tone, None, 'wav'), dest)


def tools(settings):
    silence, convert = settings.silence, settings.convert
    span = (_optional('from', 'начало (секунды или чч:мм:сс.доли); пусто — с начала',
                      'start (seconds or hh:mm:ss.ff); empty — from the beginning'),
            _optional('to', 'конец; пусто — до конца', 'end; empty — to the end'))
    quiet = (_optional('threshold_db', 'что тише, то тишина, дБ (−90…0)', 'quieter is silence, dB (−90…0)',
                       str(silence.threshold_db)),
             _optional('min_seconds', 'тишина короче не считается, секунды', 'shorter silence does not count, seconds',
                       str(silence.min_seconds)))

    def d(name, ru, en, arguments, timeout=TIMEOUT_AUDIO):
        arguments = tuple(arguments)
        if arguments and arguments[0] is AUDIO:
            arguments = (AUDIO, PATH) + arguments[1:]
        elif arguments and arguments[0] is AUDIOS:
            arguments = (AUDIOS, PATHS) + arguments[1:]
        if name in _WRITERS:
            arguments += (DEST,)
        return descriptor(name, text(ru, en), arguments, group=GROUP_AUDIO, timeout=timeout)

    return (
        (d('audio_info', 'Сведения о звуке: формат, длительность, частота, каналы, формат отсчёта, битрейт, громкость '
                         '(пик и среднее, дБ) и доля тишины. Брать перед обработкой.',
           'Facts about audio: format, duration, sample rate, channels, sample format, bitrate, loudness (peak and '
           'mean, dB) and the share of silence. Use it before processing.', (AUDIO,), TIMEOUT_INFO), audio_info),
        (d('audio_keep_fragment', 'Оставить фрагмент «от … до …», остальное удалить; новый звук. Противоположность — '
                                  'audio_delete_fragment.',
           'Keep the fragment «from … to …» and drop the rest; a new audio. The opposite is audio_delete_fragment.',
           (AUDIO,) + span), audio_keep_fragment),
        (d('audio_delete_fragment', 'Удалить кусок звука и склеить остальное. Кусок — «от … до …» (to) или «от … '
                                    'длиной …» (length), ровно одно из двух. Противоположность — audio_keep_fragment.',
           'Delete a piece of audio and join the rest. The piece is «from … to …» (to) or «from … for …» (length), '
           'exactly one of the two. The opposite is audio_keep_fragment.',
           (AUDIO, ToolArgument('from', 'text', text('начало удаляемого куска', 'the start of the piece to delete')),
            _optional('to', 'конец куска', 'the end of the piece'),
            _optional('length', 'длина куска (секунды или чч:мм:сс.доли)', 'the length of the piece'))),
         audio_delete_fragment),
        (d('audio_convert', 'Перевести звук в WAV или MP3, сменить частоту, число каналов (1 или 2), битрейт MP3.',
           'Convert audio to WAV or MP3, change the sample rate, the channel count (1 or 2), the MP3 bitrate.',
           (AUDIO, _optional('format', 'wav или mp3', 'wav or mp3', convert.default_format),
            _optional('sample_rate', 'частота, Гц', 'sample rate, Hz'), _optional('channels', '1 или 2', '1 or 2'),
            _optional('bitrate', 'битрейт MP3, кбит/с (32–320)', 'MP3 bitrate, kbit/s (32–320)'))), audio_convert),
        (d('audio_concat', 'Склеить звуки подряд по времени (паузой gap между ними).',
           'Join audio one after another in time (with a gap between them).',
           (AUDIOS, _optional('gap', 'пауза между, секунды', 'the pause between, seconds', '0'))), audio_concat),
        (d('audio_merge', 'Сложить звуки дорожками параллельно: два моно — одно стерео. Формат — качественнейший.',
           'Stack audio as parallel tracks: two mono become one stereo. The format is the best of the inputs.',
           (AUDIOS,)), audio_merge),
        (d('audio_gain', 'Изменить громкость в дБ (плюс — громче).', 'Change the loudness in dB (plus is louder).',
           (AUDIO, ToolArgument('db', 'text', text('на сколько дБ (−60…+30)', 'by how many dB (−60…+30)')))),
         audio_gain),
        (d('audio_filter', 'Частотный фильтр: lowpass, highpass, bandpass, notch (частота, добротность q) или eq '
                           '(frequency — пары «Гц:дБ» через запятую).',
           'A frequency filter: lowpass, highpass, bandpass, notch (frequency, q) or eq (frequency is "Hz:dB" pairs '
           'separated by commas).',
           (AUDIO, ToolArgument('kind', 'text', text('lowpass, highpass, bandpass, notch или eq',
                                                     'lowpass, highpass, bandpass, notch or eq')),
            _optional('frequency', 'частота, Гц (для eq — «Гц:дБ,…»)', 'frequency, Hz (for eq "Hz:dB,…")'),
            _optional('q', 'добротность (0.1–100)', 'q factor (0.1–100)'))), audio_filter),
        (d('audio_strip_silence', 'Вырезать тишину: всё тише порога дольше min_seconds.',
           'Cut out silence: everything quieter than the threshold for longer than min_seconds.', (AUDIO,) + quiet),
         audio_strip_silence),
        (d('audio_silence', 'Участки тишины и звука с временами, текстом.',
           'Stretches of silence and sound with their times, as text.', (AUDIO,) + quiet), audio_silence),
        (d('audio_spectrum', 'Спектр фрагмента (около 1000 пар «частота — дБ») и доминирующая частота, текстом.',
           'The spectrum of a fragment (about 1000 "frequency — dB" pairs) and the dominant frequency, as text.',
           (AUDIO,) + span), audio_spectrum),
        (d('audio_spectrogram', 'Спектрограмма фрагмента картинкой (png) или текстом (частоты, громкость, баланс, '
                                'атаки; musical=true — ноты и темп). Текст — для модели, которая не слышит. Звук '
                                'короче 0,5 с текстом идёт коротким профилем сам: строки по 2 мс, атаки в мс. Числа '
                                'короткого звука (громкость, огибающая, высота, стерео) — audio_measure.',
           'A spectrogram of a fragment as a picture (png) or text (frequencies, loudness, balance, onsets; '
           'musical=true adds notes and tempo). The text is for a model that cannot hear. As text, a sound shorter '
           'than 0.5 s gets the short profile by itself: 2 ms rows, onsets in ms. For the numbers of a short sound '
           '(loudness, envelope, pitch, stereo) use audio_measure.',
           (AUDIO, _optional('as', 'png или text', 'png or text', 'png')) + span +
           (_optional('axes', 'только PNG: шкалы времени, частоты и dBFS (умолчание true)',
                      'PNG only: time, frequency and dBFS scales (default true)', 'true'),) +
           (_optional('musical', 'true — ноты и темп', 'true: notes and tempo', 'false'),
            _optional('profile', 'только текст: auto (умолчание: короткий профиль сам на звуке короче 0,5 с), music '
                                 'или short (строки по 2 мс, малое окно, атаки в мс)',
                      'text only: auto (default: the short profile by itself on a sound shorter than 0.5 s), music, '
                      'or short (2 ms rows, a small window, onsets in ms)', 'auto'),
            _optional('bands_per_octave', 'только текст: полос на октаву 1–48 (пусто — 4); больше — видны близкие '
                                          'линии и боковые FM, текст шире',
                      'text only: bands per octave 1–48 (empty: 4); more shows close lines and FM sidebands, the '
                      'text gets wider'),
            _optional('pitch_events', 'только текст: true — под сеткой события высоты (ступеньки, глиссандо, '
                                      'вибрато/FM) с временами в мс',
                      'text only: true adds pitch events under the grid (steps, glides, vibrato/FM) with times in '
                      'ms', 'false'))), audio_spectrogram),
        (d('audio_generate', 'Сгенерировать тон: sine, square, triangle, sawtooth; частота, длительность, громкость '
                             '(дБ полной шкалы). Результат — WAV.',
           'Generate a tone: sine, square, triangle, sawtooth; frequency, duration, loudness (dB of full scale). The '
           'result is WAV.',
           (ToolArgument('wave', 'text', text('sine, square, triangle или sawtooth', 'sine, square, triangle or sawtooth')),
            ToolArgument('frequency', 'text', text('частота, Гц', 'frequency, Hz')),
            ToolArgument('seconds', 'text', text('длительность, секунды', 'duration, seconds')),
            _optional('db', 'громкость, дБ (−60…0)', 'loudness, dB (−60…0)', '-6'))), audio_generate),
        (d('audio_dtmf', 'Распознать DTMF-сигналы (тональный набор) с временами, текстом.',
           'Recognise DTMF tones (touch-tone dialling) with their times, as text.', (AUDIO,)), audio_dtmf),
    )
