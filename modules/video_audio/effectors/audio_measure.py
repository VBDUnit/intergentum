# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы коротких звуков (microaudio 1.3.0, пакет `analysis`): громкость, огибающая, стерео, события высоты,
линии спектра, сравнение двух звуков, сводка набора. Звук для модели, которая его не слышит: каждый отдаёт отчёт либы
текстом (`Report.text()` — заголовок, данные в блоке ```text, концовка) и его числа.

Выход — структура `{text, kind, values}`: `text` — отчёт текстом для модели; `kind` — вид отчёта либы; `values` —
скалярные поля верхнего уровня отчёта, чьи ключи по конвенции структур (вложенные списки и поля с ключами не по
конвенции — только в тексте: у сравнения имена мер с пробелами, у боковых полос — номера порядков).

Вход — сырьё или закодированный звук (`load_any`): тулы отдают сырьё, декодированное один раз. В пуле воркеров —
работа над каждым отсчётом на чистом Python (навык effectors §7). Ошибки либы (`ArgumentError` — кривые аргументы,
моно у стерео; `LimitExceededError` — слишком тяжело) — наружу, тул превращает их в текст отказа."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Field, Schema, SingleShotSession
from modules.video_audio import formats
from modules.video_audio.effectors.audio_common import audio_input, load_any
from modules.video_audio.effectors.common import PROCESS_DURATION, PYTHON_COST
from modules.video_audio.lib import microaudio

_OUTPUT = Schema((Field('text', 'str'), Field('kind', 'str'), Field('values', 'dict')))
_SCALARS = (type(None), bool, int, float, str)
#: Нет полосы: обе границы — ноль.
NO_BAND = 0.0


def _span(parameters):
    """`(start_ms, end_ms)` либы: `from_ms` ≤ 0 — с начала, `to_ms` < 0 — до конца."""
    start = parameters['from_ms'] if parameters['from_ms'] > 0 else None
    end = parameters['to_ms'] if parameters['to_ms'] >= 0 else None
    return start, end


def _band(parameters):
    low, high = parameters['band_low_hz'], parameters['band_high_hz']
    return None if low == NO_BAND and high == NO_BAND else (low, high)


def _key(name):
    return (isinstance(name, str) and name and name.isascii() and not name[0].isdigit()
            and all(char.islower() or char.isdigit() or char == '_' for char in name))


def answer(report, text):
    """Структура анализатора: текст, вид и скалярные поля отчёта с ключами по конвенции."""
    values = {key: value for key, value in report.items()
              if _key(key) and key != 'kind' and isinstance(value, _SCALARS)}
    return {'text': text, 'kind': str(report.get('kind') or ''), 'values': values}


def _window(sound, parameters):
    start, end = _span(parameters)
    if start is None and end is None:
        return sound
    return microaudio.cut(sound, start or 0.0, end, units='ms')


class LoudnessSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        report = microaudio.loudness(load_any(input), start_ms=start, end_ms=end)
        return answer(report, report.text())


class StereoSession(SingleShotSession):
    @audio_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        report = microaudio.stereo_stats(load_any(input), start_ms=start, end_ms=end)
        return answer(report, report.text())


class EnvelopeSession(SingleShotSession):
    """Огибающая текстом (`TextEnvelope`): строка — момент, дБ от пика и столбик, метки атаки, пика, полки, среза,
    хвоста; в шапке — итог `envelope_shape`. Числа — того же `envelope_shape`."""

    @audio_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        renderer = microaudio.TextEnvelope()
        renderer.max_rows = parameters['rows']
        renderer.band = _band(parameters)
        text, report = renderer.render(load_any(input), start_ms=start, end_ms=end, channel=parameters['channel'])
        return answer(report, text)


class PitchEventsSession(SingleShotSession):
    """События высоты: ступенька, глиссандо, модуляция (вибрато, FM), появление и пропадание линии. Полоса — где
    искать линии (`min_hz`…`max_hz` либы); нет полосы — умолчания либы."""

    @audio_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        band = _band(parameters)
        bounds = {} if band is None else {'min_hz': band[0], 'max_hz': band[1]}
        report = microaudio.pitch_events(load_any(input), channel=parameters['channel'], start_ms=start, end_ms=end,
                                         **bounds)
        return answer(report, report.text())


class PartialsSession(SingleShotSession):
    """Линии спектра со временем жизни, f0, гармоники, неплатность, боковые FM/AM, кольцевая; вердикт «чем сделано»."""

    @audio_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        report = microaudio.partials(load_any(input), start_ms=start, end_ms=end, max_lines=parameters['max_lines'],
                                     channel=parameters['channel'])
        return answer(report, report.text())


def _sounds(input):
    return [load_any(chunk) for chunk in (input if isinstance(input, (list, tuple)) else [input])]


class SummarySession(SingleShotSession):
    """Сводка набора: строка на звук (длина, пики, громкость, яркость, корреляция, огибающая, f0, вердикт,
    предупреждения). Отрезок `from_ms`…`to_ms` — у каждого звука; имена — параметром (видимые имена вложений)."""

    @audio_input
    def process(self, input, parameters):
        sounds = [_window(sound, parameters) for sound in _sounds(input)]
        names = list(parameters['names']) or None
        report = microaudio.summarize(sounds, names=names)
        result = answer(report, report.text())
        result['values']['rows'] = report['rows']
        result['values']['captions'] = report['captions']
        return result


class ComparisonSession(SingleShotSession):
    """Два звука рядом: меры и разностная сетка. Выравнивание — по первой атаке (`onset`), по началу (`start`) или
    сдвигом `b` на `shift_ms` (`shift`); окно `from_ms`…`to_ms` — от выровненного начала."""

    @audio_input
    def process(self, input, parameters):
        first, second = _sounds(input)
        align = parameters['align']
        start, end = _span(parameters)
        report = microaudio.compare(first, second, align=parameters['shift_ms'] if align == 'shift' else align,
                                    start_ms=start, end_ms=end)
        return answer(report, report.text())


def _fragment():
    return (Field('from_ms', 'float', default=0.0), Field('to_ms', 'float', default=-1.0))


def effectors(settings):
    """Паспорта анализаторов коротких звуков: вход — любой поддержанный звук (тулы дают сырьё)."""
    measure = settings.measure
    common = dict(input_types=formats.AUDIO_HINTS, execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION,
                  cost=PYTHON_COST, output_schema=_OUTPUT)
    channel = (Field('channel', 'int', default=-1),)
    band = (Field('band_low_hz', 'float', default=NO_BAND), Field('band_high_hz', 'float', default=NO_BAND))
    return [
        Analyzer(name='analyzer_audio_loudness', session=LoudnessSession, parameters=_fragment(), **common),
        Analyzer(name='analyzer_audio_stereo', session=StereoSession, parameters=_fragment(), **common),
        Analyzer(name='analyzer_audio_envelope', session=EnvelopeSession,
                 parameters=_fragment() + channel + band + (Field('rows', 'int', default=measure.envelope_rows),),
                 **common),
        Analyzer(name='analyzer_audio_pitch_events', session=PitchEventsSession,
                 parameters=_fragment() + channel + band, **common),
        Analyzer(name='analyzer_audio_partials', session=PartialsSession,
                 parameters=_fragment() + channel + (Field('max_lines', 'int', default=measure.partials_lines),),
                 **common),
        Analyzer(name='analyzer_audio_summary', session=SummarySession,
                 parameters=_fragment() + (Field('names', 'list', default=[]),), **common),
        Analyzer(name='analyzer_audio_comparison', session=ComparisonSession,
                 parameters=_fragment() + (Field('align', 'str', default='onset'),
                                           Field('shift_ms', 'float', default=0.0)), **common),
    ]
