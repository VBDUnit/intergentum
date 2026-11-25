# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы замера коротких звуков (microaudio 1.3.0, пакет `analysis`): звук для модели, которая его не слышит, — числами
и текстом. Три тула по задачам, а не по функциям либы:

- `audio_measure` — измерить один звук: что мерить (`what`) — сводка, громкость, огибающая, стерео, высота, линии
  спектра; отрезок, канал, полоса;
- `audio_compare` — сравнить два звука, выровненных по атаке, началу или сдвигом;
- `audio_summarize` — сводка набора звуков таблицей.

Тело тонкое: вход декодируется один раз (декодер модуля в пуле), меряют анализаторы модуля в пуле
(`effectors/audio_measure.py`), ответ — их тексты. Пределы длины — `limits.ANALYSIS_SECONDS` (довод там же): право
роли — первая линия, тело — вторая. Снапшот-контракт — «рестарт», как у всех тулов модуля."""
from kernel.multimodal import EffectorInputError
from kernel.tools import ToolArgument
from modules.video_audio import limits, pcm, texts
from modules.video_audio.lib import microaudio
from modules.video_audio.tools.common import (GROUP_AUDIO, TIMEOUT_AUDIO, TIMEOUT_SET, Refusal, audio_window, descriptor,
                                              fragment, invoke, number, refusing, source, sources, text)
from modules.video_audio.tools.progress import Progress

#: `what` → анализатор модуля. Сводка — тот же анализатор, что у `audio_summarize`, на одном звуке.
ANALYZERS = {'summary': 'analyzer_audio_summary', 'loudness': 'analyzer_audio_loudness',
             'envelope': 'analyzer_audio_envelope', 'stereo': 'analyzer_audio_stereo',
             'pitch': 'analyzer_audio_pitch_events', 'partials': 'analyzer_audio_partials'}
#: Замеры, которым нужен канал и полоса (у громкости и стерео — все каналы сразу, у сводки — звук целиком).
WITH_CHANNEL = ('envelope', 'pitch', 'partials')
WITH_BAND = ('envelope', 'pitch')
ALIGNS = ('onset', 'start')


def _seconds_text(ms):
    return f'{ms / 1000.0:.3f}'.rstrip('0').rstrip('.')


def measures(what):
    """`what` → замеры по порядку, без повторов; неизвестное — отказ с перечнем."""
    found = []
    for item in (what or '').split(','):
        name = item.strip()
        if not name:
            continue
        if name not in ANALYZERS:
            raise ValueError(f'what: {", ".join(limits.MEASURES)} separated by commas, got {item.strip()!r}')
        if name not in found:
            found.append(name)
    if not found:
        raise ValueError(f'what: {", ".join(limits.MEASURES)} separated by commas')
    return found


def channel_of(value):
    """Номер канала с 0; пусто — среднее всех каналов (`-1` либы)."""
    if not (value or '').strip():
        return -1
    found = number(value, 'channel', 0, limits.MEASURE_CHANNEL)
    if found != int(found):
        raise ValueError(f'channel: a whole number 0..{limits.MEASURE_CHANNEL}, got {value!r}')
    return int(found)


def band_of(value):
    """Полоса «нижняя-верхняя» в Гц → `(low, high)`; пусто — `(0, 0)`, без полосы."""
    text_ = (value or '').strip()
    if not text_:
        return 0.0, 0.0
    low_text, separator, high_text = text_.partition('-')
    if not separator:
        raise ValueError(f'band: "low-high" in Hz such as "5000-7000", got {value!r}')
    low = number(low_text, 'band low', *limits.BAND_HZ)
    high = number(high_text, 'band high', *limits.BAND_HZ)
    if high <= low:
        raise ValueError(f'band: the high edge must be above the low one, got {value!r}')
    return low, high


async def _short_window(chunk, window, *, whole=False):
    try:
        raw, _ = await audio_window(chunk, window, limit_ms=limits.ANALYSIS_SECONDS * 1000.0)
    except EffectorInputError as error:
        reason, _, length = error.text.partition(':')
        if reason != 'video_audio.window_long':
            raise
        key = 'sound_too_long' if whole else 'measure_too_long'
        name = chunk.visible_name
        if length:
            raise Refusal(texts.text(key, name=name, length=_seconds_text(float(length)),
                                     limit=limits.ANALYSIS_SECONDS)) from None
        raise Refusal(texts.text('analysis_limit', limit=limits.ANALYSIS_SECONDS)) from None
    return raw


@refusing
async def audio_measure(what, channel, band, audio=None, path='', **span):
    wanted = measures(what)
    channel, (low, high) = channel_of(channel), band_of(band)
    window = fragment(span.get('from'), span.get('to'))
    chunk = await source(audio, path, 'audio')
    raw = await _short_window(chunk, window)
    info = pcm.info(raw)
    if info['duration_ms'] == 0:
        total = info.get('source_duration_ms')
        raise Refusal(texts.text('empty_fragment', length=_seconds_text(total) if total is not None else '—'))
    count = len(info['tracks'])
    if channel >= count:
        raise Refusal(texts.text('no_channel', channel=channel, count=count))
    basis = {'edited': 'edited_audio_time', 'video': 'attached_video_time'}.get(info.get('time_basis'))
    answers = [texts.text(basis)] if basis else []
    for name in wanted:
        if name == 'stereo' and count < 2:
            answers.append(texts.text('mono_no_stereo'))
            continue
        parameters = {}
        if name in WITH_CHANNEL:
            parameters['channel'] = channel
        if name in WITH_BAND:
            parameters.update(band_low_hz=low, band_high_hz=high)
        if name == 'summary':
            parameters['names'] = [chunk.visible_name]
        found = await invoke(ANALYZERS[name], [raw] if name == 'summary' else raw, parameters)
        answers.append(found['text'])
    return '\n\n'.join(answers)


async def _short_raws(chunks):
    raws = []
    progress = Progress()
    for chunk in chunks:
        await progress.ctx.kernel_wait_world_resumed_async()
        raws.append(await _short_window(chunk, fragment(None, None), whole=True))
        progress.show('progress_items', done=len(raws), total=len(chunks))
    return raws


def align_of(value):
    """`onset` / `start` или сдвиг второго звука в секундах (± предел) → параметры сравнения."""
    text_ = (value or '').strip() or 'onset'
    if text_ in ALIGNS:
        return {'align': text_, 'shift_ms': 0.0}
    shift = number(text_, 'align', -limits.ALIGN_SECONDS, limits.ALIGN_SECONDS)
    return {'align': 'shift', 'shift_ms': shift * 1000.0}


@refusing
async def audio_compare(align, audio=None, path='', **span):
    aligned = align_of(align)
    window = fragment(span.get('from'), span.get('to'))
    chunks = await sources(audio, path, 'audio')
    if len(chunks) != 2:
        raise Refusal(texts.text('exactly_two', count=len(chunks)))
    raws = await _short_raws(chunks)
    found = await invoke('analyzer_audio_comparison', raws, window | aligned)
    return f'a = {chunks[0].visible_name}\nb = {chunks[1].visible_name}\n\n{found["text"]}'


@refusing
async def audio_summarize(audio=None, path=''):
    chunks = await sources(audio, path, 'audio')
    if len(chunks) > limits.SUMMARY_SOUNDS:
        raise Refusal(texts.text('too_many_sounds', count=len(chunks), limit=limits.SUMMARY_SOUNDS))
    report = microaudio.Report(kind='summarize', rows=[], captions=[])
    progress = Progress()
    whole = fragment(None, None)
    for chunk in chunks:
        await progress.ctx.kernel_wait_world_resumed_async()
        raw = await _short_window(chunk, whole, whole=True)
        found = await invoke('analyzer_audio_summary', [raw], {'names': [chunk.visible_name]})
        report['rows'].extend(found['values']['rows'])
        report['captions'].extend(found['values']['captions'])
        progress.show('progress_measured', done=len(report['rows']), total=len(chunks))
    return report.text()


def tools(settings):
    """Дескрипторы и тела: `audio_measure`, `audio_compare`, `audio_summarize`."""
    limit = limits.ANALYSIS_SECONDS

    def optional(name, ru, en, default=''):
        return ToolArgument(name, 'text', text(ru, en), optional=True, default=default)

    one = (ToolArgument('audio', 'chunks', text('одно вложение звука; либо path', 'one audio attachment; or path'),
                       optional=True),
           optional('path', 'путь к звуковому файлу вместо вложения', 'a path to an audio file instead of an attachment'))
    span = (optional('from', 'начало отрезка (секунды, например 0.012, или чч:мм:сс.доли); пусто — с начала',
                     'the start of the fragment (seconds such as 0.012, or hh:mm:ss.ff); empty — from the beginning'),
            optional('to', 'конец отрезка; пусто — до конца', 'the end of the fragment; empty — to the end'))

    def many(ru, en):
        return (ToolArgument('audio', 'chunks', text(ru, en), optional=True),
                optional('path', 'пути к звуковым файлам вместо вложений, по одному на строку',
                         'paths to audio files instead of attachments, one per line'))

    measure = descriptor(
        'audio_measure',
        text('Измерить короткий звук числами — для модели, которая его не слышит. what=summary (умолчание) — одна '
             'строка: длина, пик и истинный пик, громкость (LUFS), яркость, стерео-корреляция, форма огибающей, '
             'основной тон, догадка «из чего сделан», предупреждения. Или через запятую: loudness — громкость по EBU '
             'R128 и истинный пик; envelope — как громкость растёт и спадает: строка на момент, атака, полка, срез, '
             'хвост; stereo — корреляция и потеря в моно по полосам, предупреждение о противофазе; pitch — ступеньки, '
             'глиссандо, вибрато и FM, появление и пропадание линий; partials — линии спектра, f0, гармоники, боковые '
             'FM/AM, кольцевая модуляция: из чего сделан звук. Брать, чтобы проверить сделанный звук или разобрать '
             f'образец: звуки интерфейса, сигналы, реплику. Не больше {limit} с за раз: отрезок — from и to. band '
             '(«5000-7000», Гц) сужает огибающую и высоту до одной линии; channel (с 0) — один канал вместо смеси. '
             'Ответ — тексты отчётов с числами; у догадок рядом их основание. Для длинных записей — '
             'audio_spectrogram с as=text; слух человека не заменяет.',
             'Measure a short sound by numbers, for a model that cannot hear it. what=summary (default) gives one '
             'line: length, peak and true peak, loudness (LUFS), brightness, stereo correlation, envelope shape, '
             'fundamental, a guess at what the sound is made of, warnings. Or comma-separated: loudness — EBU R128 '
             'loudness and true peak; envelope — how loudness rises and falls: a row per moment, attack, hold, cut, '
             'tail; stereo — correlation and mono fold-down loss by bands, antiphase warnings; pitch — steps, glides, '
             'vibrato and FM, lines starting and stopping; partials — spectral lines, f0, harmonics, FM/AM '
             'sidebands, ring modulation: what the sound is made of. Use it to check a sound you made or to take a '
             f'sample apart: interface sounds, signals, a spoken phrase. At most {limit} s at once: from and to pick '
             'the fragment. band ("5000-7000", Hz) narrows envelope and pitch to one line; channel (from 0) takes one '
             'channel instead of the mix. Returns the reports as text with numbers; every guess comes with its basis. '
             'For long recordings use audio_spectrogram with as=text; it does not replace a human listening.'),
        one + (optional('what', 'что мерить: summary, или через запятую loudness, envelope, stereo, pitch, partials',
                        'what to measure: summary, or comma-separated loudness, envelope, stereo, pitch, partials',
                        settings.measure.what),) + span
        + (optional('channel', 'номер канала с 0; пусто — среднее всех каналов',
                    'channel number from 0; empty — the mean of all channels'),
           optional('band', 'полоса «нижняя-верхняя» в Гц, например 5000-7000; пусто — весь звук',
                    'a "low-high" band in Hz such as 5000-7000; empty — the whole sound')),
        group=GROUP_AUDIO, timeout=TIMEOUT_AUDIO)
    compare = descriptor(
        'audio_compare',
        text('Сравнить два коротких звука рядом: выровнять по первой атаке (align=onset, умолчание), по началу '
             '(start) или сдвигом второго на столько-то секунд; меры обоих и разница (громкость, истинный пик, '
             'огибающая, стерео, события высоты, f0, сильнейшая линия, догадка о спектре) и разностная спектрограмма '
             '(кто где громче). Брать, чтобы сверить свой звук с образцом или два варианта между собой. from и to — '
             f'окно от выровненного начала. Каждый звук — не длиннее {limit} с (длиннее — сначала '
             'audio_keep_fragment). Ответ — текст. Громкость вариантов сначала выровнять: тише кажется приятнее.',
             'Compare two short sounds side by side: aligned by the first attack (align=onset, default), by the start '
             '(start) or with the second shifted by some seconds; the measures of both with differences (loudness, '
             'true peak, envelope, stereo, pitch events, f0, strongest line, spectrum guess) and a difference '
             'spectrogram (which one is louder where). Use it to check your sound against a sample, or two variants '
             f'against each other. from and to are the window from the aligned start. Each sound at most {limit} s '
             '(longer — take a fragment with audio_keep_fragment first). Returns text. Even out the loudness of '
             'variants first: quieter seems nicer.'),
        many('ровно два вложения звука: a и b; либо path', 'exactly two audio attachments: a and b; or path')
        + (optional('align', 'onset (по первой атаке), start (по началу) или сдвиг b в секундах, например 0.05 или '
                             '-0.02', 'onset (by the first attack), start (by the start) or a shift of b in seconds '
                                      'such as 0.05 or -0.02', 'onset'),) + span,
        group=GROUP_AUDIO, timeout=TIMEOUT_AUDIO)
    summarize = descriptor(
        'audio_summarize',
        text('Сводка набора звуков таблицей, строка на звук: длина, частота, каналы, пик, истинный пик, громкость '
             '(LUFS), яркость, стерео-корреляция, форма огибающей, атака, полка, f0, догадка о спектре, '
             'предупреждения (противофаза, потеря в моно, перегруз). Брать, чтобы набор (звуки интерфейса, сигналы) '
             f'был ровным по громкости и характеру. От 2 до {limits.SUMMARY_SOUNDS} звуков, каждый — не длиннее '
             f'{limit} с. Ответ — текст.',
             'A table for a set of sounds, a row per sound: length, sample rate, channels, peak, true peak, loudness '
             '(LUFS), brightness, stereo correlation, envelope shape, attack, hold, f0, spectrum guess, warnings '
             '(antiphase, mono loss, clipping). Use it to keep a set (interface sounds, signals) even in loudness '
             f'and character. 2 to {limits.SUMMARY_SOUNDS} sounds, each at most {limit} s. Returns text.'),
        many('от двух звуков, по порядку; либо path', 'two or more audio attachments, in order; or path'),
        group=GROUP_AUDIO, timeout=TIMEOUT_SET)
    return ((measure, audio_measure), (compare, audio_compare), (summarize, audio_summarize))
