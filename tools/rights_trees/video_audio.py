# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав роли модуля видео и звука (`modules/video_audio/.roles/operator.md`, раздел `tools:`): настоящие
ограничения каждого аргумента (решение владельца 02.11 «безобидных аргументов не бывает»; гайд сессии контент-модулей,
шаблоны навыка `roles` §4а). Числа — из таблицы потолков модуля `modules/video_audio/limits.py`; предел кадров за вызов — умолчание настройки
`[frames].max_per_call` (схема `modules/video_audio/schema.py`).

Деревья строятся структурой (словари и списки) и печатаются блочным YAML движка утверждений: строки, которые прочитались
бы не строкой или не тем текстом, — в двойных кавычках с экранированием (`\\x00`, `\\u2028`). Раздел `tools:` роли —
вывод генератора без ручной правки; проза роли (после второго `---`) и шапка до `tools:` не трогаются.

Запуск (из корня репозитория):
    python tools/rights_trees/video_audio.py           — напечатать раздел `tools:`;
    python tools/rights_trees/video_audio.py --write   — записать его в роль;
    python tools/rights_trees/video_audio.py --check   — код выхода 1, если роль разошлась с генератором."""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from modules.video_audio import limits as L  # noqa: E402  (корень репозитория — в пути выше)
from modules.video_audio.schema import FramesSettings  # noqa: E402

#: Времён в `times` у `video_frames` — не больше умолчания настройки `[frames].max_per_call` (одна правда: умолчание
#: схемы, с ним сверяется `#@ default` в `settings.toml`). Роль — файл поставки: настройки оператора генератор не видит.
#: Оператор поднял настройку — агент роли получает больше кадров только шагом `step` (право шага кадров не считает), а
#: список времён право держит на умолчании; опустил — лишнее отказывает тело текстом.
FRAMES_PER_CALL = FramesSettings().max_per_call

ROLE = os.path.join(ROOT, 'modules', 'video_audio', '.roles', 'operator.md')

# --- печать дерева ---

_PLAIN = re.compile(r'^[A-Za-z_][A-Za-z0-9_.]*$')
_WORDS = {'true', 'false', 'yes', 'no', 'null', 'on', 'off', 'y', 'n', '~'}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if _PLAIN.match(value) and value.casefold() not in _WORDS:
        return value
    out = []
    for char in value:
        code = ord(char)
        if char in '"\\':
            out.append('\\' + char)
        elif code < 0x20 or code == 0x7f or 0x80 <= code <= 0xa0:
            out.append(f'\\x{code:02x}')
        elif code > 0x7e and not char.isprintable() or char in '  　 ' or 0x2000 <= code <= 0x200f \
                or 0x202a <= code <= 0x202f or 0x205f <= code <= 0x2069 or code == 0xfeff:
            out.append(f'\\u{code:04x}')
        else:
            out.append(char)
    return '"' + ''.join(out) + '"'


def _emit(node, indent, lines):
    pad = ' ' * indent
    for key, value in node.items():
        if isinstance(value, dict):
            lines.append(f'{pad}{key}:')
            _emit(value, indent + 2, lines)
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f'{pad}{key}:')
            for item in value:
                sub = []
                _emit(item, indent + 4, sub)
                lines.append(f'{pad}  - {sub[0].lstrip()}')
                lines.extend(sub[1:])
        elif isinstance(value, (list, tuple)):
            lines.append(f'{pad}{key}: [{", ".join(_scalar(item) for item in value)}]')
        else:
            lines.append(f'{pad}{key}: {_scalar(value)}')


def dump(tree):
    lines = []
    _emit(tree, 0, lines)
    return '\n'.join(lines) + '\n'


# --- узлы ---

def node(name, **params):
    return {'assert': name, **params}


def all_(*inners):
    return node('bool.all', inners=list(inners))


def any_(*inners):
    return node('bool.at_least_n', n=1, inners=list(inners))


def not_(inner):
    return node('bool.not', inner=inner)


def length(low, high):
    return node('str.length_in_range', min=low, max=high)


def chars(allowed):
    return node('str.chars_only_from', chars=allowed)


def parts_at_most(separators, n):
    """Частей по разделителям не больше `n` (пустые считаются)."""
    return not_(node('str.split_at_least_n', separators=list(separators), n=n + 1, inner=node('any.is_provided')))


def parts_at_least(separators, n):
    return node('str.split_at_least_n', separators=list(separators), n=n, inner=node('any.is_provided'))


def nth(separators, n, inner, from_end=False):
    params = {'separators': list(separators), 'n': n}
    if from_end:
        params['from_end'] = True
    params['inner'] = inner
    return node('str.split_nth_asserts', **params)


def trimmed(inner):
    return node('str.norm.trimmed', inner=inner)


EMPTY = length(0, 0)
DIGITS = '0123456789'


def or_empty(tree):
    """Необязательный текстовый аргумент с умолчанием `''`: пусто (тело берёт своё умолчание) или значение формы."""
    return any_(EMPTY, tree)


# --- шаблоны (гайд §4; навык `roles` §4а) ---

FLAG = node('str.value_in', values=['true', 'false'], case_sensitive=False)


def values(items, case_sensitive=True):
    return node('str.value_in', values=[str(item) for item in items], case_sensitive=case_sensitive)


def integer(low, high):
    """Целое в диапазоне: только цифры (без `inf`, `nan`, `1e400`, `+`, `_`, юникодных цифр), потом смысл."""
    return all_(length(1, len(str(high)) + 1), chars(DIGITS), node('str.as_number', inner=node('num.in_range', min=low,
                                                                                                 max=high)))


def decimal(low, high, signed=False):
    """Дробное в диапазоне: цифры и точка (знак — если диапазон знаковый), конечное (`num.is_finite_in_range`)."""
    allowed = DIGITS + '.' + ('+-' if signed else '')
    return all_(length(1, 12), chars(allowed),
                node('str.as_number', inner=node('num.is_finite_in_range', min=low, max=high)))


def _number(low, high):
    return node('str.as_number', inner=node('num.is_finite_in_range', min=low, max=high))


def _within(max_seconds):
    """Время часами-минутами-секундами не позже `max_seconds`: сравнение по частям, как у слов в словаре (часы, потом
    минуты, потом секунды); нет части часов — часы ноль."""
    top_h, rest = divmod(max_seconds, 3600)
    top_m, top_s = divmod(rest, 60)

    def hours(low, high):
        branches = [parts_at_most(':', 2)] if low <= 0 <= high else []
        return any_(*branches, nth(':', 3, _number(low, high), from_end=True))

    def minutes(low, high):
        return nth(':', 2, _number(low, high), from_end=True)

    last = [minutes(0, top_m - 1)] if top_m >= 1 else []
    last.append(all_(minutes(top_m, top_m), nth(':', 1, _number(0, top_s), from_end=True)))
    options = [hours(0, top_h - 1)] if top_h >= 1 else []
    options.append(all_(hours(top_h, top_h), any_(*last)))
    return any_(*options)


def clock(max_seconds):
    """`мм:сс[.доли]` или `ч:мм:сс[.доли]` — как разбирает тело (`tools/common.py::seconds`, `_CLOCK`): минуты и
    секунды — одна-две цифры до 59, доли — цифры после точки, часы — одна-две цифры; всё время — не позже
    `max_seconds`."""
    seconds_part = all_(length(1, 9), chars(DIGITS + '.'), parts_at_most('.', 2),
                        nth('.', 1, all_(length(1, 2), chars(DIGITS))),
                        any_(node('str.contains_none_of_chars', chars='.'), nth('.', 2, all_(length(1, 6), chars(DIGITS)))),
                        _number(0, 59.999999))
    two_digits = all_(length(1, 2), chars(DIGITS), _number(0, 59))
    hours = all_(length(1, 2), chars(DIGITS))
    return all_(length(3, 16), chars(DIGITS + '.:'), parts_at_least(':', 2), parts_at_most(':', 3),
                nth(':', 1, seconds_part, from_end=True), nth(':', 2, two_digits, from_end=True),
                any_(parts_at_most(':', 2), nth(':', 3, hours, from_end=True)), _within(max_seconds))


def time(max_seconds):
    """Время: секунды числом или часами-минутами-секундами (тело принимает обе формы)."""
    return any_(decimal(0, max_seconds), clock(max_seconds))


def times_list(max_seconds, count):
    """Времена через запятую (тело: `split(',')`, края режет, пустые пропускает): не больше `count`, хотя бы одно."""
    return all_(length(1, count * 18), chars(DIGITS + '.:, '),
                node('str.split_at_least_n', separators=[','], n=1, inner=trimmed(length(1, 16))),
                not_(node('str.split_at_least_n', separators=[','], n=count + 1, inner=trimmed(length(1, 16)))),
                node('str.split_each', separators=[','], inner=trimmed(any_(EMPTY, time(max_seconds)))))


#: Управляющие и невидимые пробельные символы (полный набор — `own_trees.py::NS1` гайда): тела режут края и строки
#: (`strip`, `splitlines`), утверждения — нет.
INVISIBLE = (''.join(chr(code) for code in range(0x20)) + '\x7f\x85\xa0 ' + ''.join(chr(code) for code in range(
    0x2000, 0x2010)) + '  ' + ''.join(chr(code) for code in range(0x202a, 0x2030)) + ' ⁠'
    + '⁦⁧⁨⁩　﻿')
WHERE = any_(node('path.inside', dir='{{global.working_dir}}'), node('path.on_virtual'))


def path_form(invisible=INVISIBLE):
    return [length(1, L.PATH_LENGTH), node('str.contains_none_of_chars', chars=invisible),
            not_(node('str.starts_with', prefix=' ')), not_(node('str.ends_with', suffix=' '))]


#: Путь входного файла: рабочая папка или виртуальный носитель (точки лент `/mnt/feed`, `/mnt/temp`, `/mnt/results`).
#: Расширение не судится: файл из архива бывает `.bin`, тело распознаёт звук и видео по байтам и честно отказывает.
PATH = or_empty(all_(*path_form(), WHERE))


def paths(count):
    """Пути по одному на строку (тело: `splitlines`, края режет, пустые строки пропускает): переводы строк, кроме
    `\\n`, запрещены — тогда разбиение права и тела совпадает; строк с путями — от двух до `count`."""
    invisible = INVISIBLE.replace('\n', '')
    line = all_(*path_form(), WHERE)
    return or_empty(all_(length(3, count * (L.PATH_LENGTH + 1)),
                         node('str.contains_none_of_chars', chars=invisible),
                         node('str.split_at_least_n', separators=['\n'], n=2, inner=length(1, L.PATH_LENGTH)),
                         not_(node('str.split_at_least_n', separators=['\n'], n=count + 1,
                                   inner=length(1, L.PATH_LENGTH))),
                         node('str.split_each', separators=['\n'], inner=any_(EMPTY, line))))


def dest(extensions):
    """Куда записать результат: рабочая папка или виртуальный носитель, расширение — по виду результата."""
    return or_empty(all_(*path_form(), node('path.ext_in', list=';'.join(extensions)), WHERE))


def _audio_one(seconds, total, flac, lossy):
    """Один звук: бинарный, звук по байтам; длительность по шапке до `seconds`. Где длительность синхронно по шапке
    4 КиБ не узнать (обложка в ID3 у mp3, отступ и картинка в метаданных FLAC длиннее шапки — утверждение падает, и
    узел `bool.at_least_n` решает другими ветками), — вес: FLAC — до `flac`, сжатый с потерями — до `lossy` байт. У WAV
    шапка с размером данных — в первых байтах: его длительность узнаётся всегда."""
    return all_(node('chunk.is_binary_with_size_in_range', min=1, max=total), node('audio.is_content'),
                any_(node('audio.duration', inner=node('num.is_finite_in_range', min=0, max=seconds * 1000)),
                     all_(node('audio.is_flac'), node('chunk.size_in_range', min=1, max=flac)),
                     all_(node('audio.is_encoded', lossy='lossy'), node('chunk.size_in_range', min=1, max=lossy))))


AUDIO = node('chunk.each_asserts', min=1, max=1,
             inner=_audio_one(L.AUDIO_SECONDS, L.AUDIO_BYTES, L.AUDIO_FLAC_BYTES, L.AUDIO_LOSSY_BYTES))
AUDIOS = node('chunk.each_asserts', min=2, max=L.AUDIO_MANY,
              inner=_audio_one(L.AUDIO_MANY_SECONDS, L.AUDIO_MANY_BYTES, L.AUDIO_MANY_FLAC_BYTES,
                               L.AUDIO_MANY_LOSSY_BYTES))
VIDEO = node('chunk.each_asserts', min=1, max=1,
             inner=all_(node('chunk.is_binary_with_size_in_range', min=1, max=L.VIDEO_BYTES), node('video.is_content')))

#: Короткий звук сравнения и сводки (анализ microaudio 1.3.0): длительность по шапке — до `ANALYSIS_SECONDS`.
SHORT = _audio_one(L.ANALYSIS_SECONDS, L.ANALYSIS_BYTES, L.ANALYSIS_FLAC_BYTES, L.ANALYSIS_LOSSY_BYTES)
AUDIO_PAIR = node('chunk.each_asserts', min=2, max=2, inner=SHORT)
AUDIO_SET = node('chunk.each_asserts', min=2, max=L.SUMMARY_SOUNDS, inner=SHORT)

AUDIO_TIME = time(L.AUDIO_TIME)
VIDEO_TIME = time(L.VIDEO_SECONDS)
LANGUAGE = all_(length(2, L.LANGUAGE_LENGTH), chars('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-'),
                not_(node('str.starts_with', prefix='-')), not_(node('str.ends_with', suffix='-')))
TRACK = or_empty(any_(integer(0, L.TRACK_NUMBER), LANGUAGE))
EQ_ITEM = any_(EMPTY, decimal(*L.FILTER_HZ),
               all_(parts_at_least(':', 2), parts_at_most(':', 2), nth(':', 1, trimmed(decimal(*L.FILTER_HZ))),
                    nth(':', 2, trimmed(decimal(*L.EQ_DB, signed=True)))))
#: Частота фильтра: одно число (lowpass, highpass, bandpass, notch) или полосы eq «Гц:дБ» через запятую.
FREQUENCY = or_empty(all_(length(1, L.EQ_BANDS * 24), chars(DIGITS + '.:,+- '),
                          node('str.split_at_least_n', separators=[','], n=1, inner=trimmed(length(1, 24))),
                          not_(node('str.split_at_least_n', separators=[','], n=L.EQ_BANDS + 1,
                                    inner=trimmed(length(1, 24)))),
                          node('str.split_each', separators=[','], inner=trimmed(EQ_ITEM))))
#: Что мерить (`audio_measure`, тело: `split(',')`, края режет, пустые пропускает, повторы схлопывает): слова закрытого
#: перечня через запятую, хотя бы одно, не больше шести частей.
_SEP = [',']
WHAT = all_(length(1, 64), chars('abcdefghijklmnopqrstuvwxyz, '),
            node('str.split_at_least_n', separators=_SEP, n=1, inner=trimmed(length(1, 16))),
            not_(node('str.split_at_least_n', separators=_SEP, n=len(L.MEASURES) + 1, inner=node('any.is_provided'))),
            node('str.split_each', separators=_SEP, inner=trimmed(any_(EMPTY, values(L.MEASURES)))))
#: Полоса «нижняя-верхняя» в Гц (тело: `partition('-')`, числа без знака; «верхняя выше нижней» — тело).
BAND = or_empty(all_(length(3, 25), chars(DIGITS + '.-'), parts_at_least('-', 2), parts_at_most('-', 2),
                     nth('-', 1, decimal(*L.BAND_HZ)), nth('-', 2, decimal(*L.BAND_HZ))))
#: Выравнивание сравнения: по атаке, по началу или сдвиг второго звука в секундах (со знаком).
ALIGN = any_(values(('onset', 'start')), decimal(-L.ALIGN_SECONDS, L.ALIGN_SECONDS, signed=True))
AUDIO_OUT = ('wav', 'wave', 'mp3')
WAV_OUT = ('wav', 'wave')
#: `video_extract_audio format=copy`: дорожка как есть — расширение её кодека (тело сверяет с кодеком).
TRACK_OUT = ('wav', 'wave', 'aac', 'mp3', 'opus', 'ogg', 'flac')
PNG_OUT = ('png',)

# --- конвенция ролей: «вопросы вверх по лестнице» (те же деревья, что у стоковых ролей модуля ролей) ---

TEXT_MESSAGE = length(1, 19920)
CHUNKS_MESSAGE = node('chunk.each_asserts', min=1, max=16, inner=node('chunk.size_in_range', min=0, max=2147483647))
VARIANTS = all_(length(1, 9 * 206), node('str.split_each', separators=['\n'], inner=length(0, 205)),
                not_(node('str.split_at_least_n', separators=['\n'], n=10, inner=node('any.is_provided'))))
ANSWER = length(1, 92050)


def audio_input():
    return {'audio': AUDIO, 'path': PATH}


def span(time_tree):
    return {'from': or_empty(time_tree), 'to': or_empty(time_tree)}


#: Тул → аргумент → дерево. Порядок тулов и аргументов — как в роли.
RIGHTS = (
    ('audio_info', audio_input()),
    ('audio_keep_fragment', {**audio_input(), **span(AUDIO_TIME), 'dest': dest(AUDIO_OUT)}),
    ('audio_delete_fragment', {**audio_input(), 'from': AUDIO_TIME, 'to': or_empty(AUDIO_TIME),
                               'length': or_empty(AUDIO_TIME), 'dest': dest(AUDIO_OUT)}),
    ('audio_convert', {**audio_input(), 'format': values(('wav', 'mp3')), 'sample_rate': or_empty(values(L.SAMPLE_RATES)),
                       'channels': or_empty(values((1, 2))), 'bitrate': or_empty(values(L.MP3_BITRATES)),
                       'dest': dest(AUDIO_OUT)}),
    ('audio_concat', {'audio': AUDIOS, 'path': paths(L.AUDIO_MANY), 'gap': time(L.GAP_SECONDS),
                      'dest': dest(AUDIO_OUT)}),
    ('audio_merge', {'audio': AUDIOS, 'path': paths(L.AUDIO_MANY), 'dest': dest(AUDIO_OUT)}),
    ('audio_gain', {**audio_input(), 'db': decimal(*L.GAIN_DB, signed=True), 'dest': dest(AUDIO_OUT)}),
    ('audio_filter', {**audio_input(), 'kind': values(('lowpass', 'highpass', 'bandpass', 'notch', 'eq')),
                      'frequency': FREQUENCY, 'q': or_empty(decimal(*L.FILTER_Q)), 'dest': dest(AUDIO_OUT)}),
    ('audio_strip_silence', {**audio_input(), 'threshold_db': decimal(*L.SILENCE_DB, signed=True),
                             'min_seconds': decimal(*L.SILENCE_SECONDS), 'dest': dest(AUDIO_OUT)}),
    ('audio_silence', {**audio_input(), 'threshold_db': decimal(*L.SILENCE_DB, signed=True),
                       'min_seconds': decimal(*L.SILENCE_SECONDS)}),
    ('audio_spectrum', {**audio_input(), **span(AUDIO_TIME)}),
    ('audio_spectrogram', {**audio_input(), 'as': values(('png', 'text')), **span(AUDIO_TIME), 'musical': FLAG,
                           'profile': values(L.PROFILES), 'bands_per_octave': or_empty(integer(*L.BANDS_PER_OCTAVE)),
                           'pitch_events': FLAG, 'dest': dest(PNG_OUT)}),
    ('audio_generate', {'wave': values(('sine', 'square', 'triangle', 'sawtooth')), 'frequency': decimal(*L.TONE_HZ),
                        'seconds': decimal(*L.TONE_SECONDS), 'db': decimal(*L.TONE_DB, signed=True),
                        'dest': dest(WAV_OUT)}),
    ('audio_dtmf', audio_input()),
    ('audio_measure', {**audio_input(), 'what': WHAT, **span(AUDIO_TIME),
                       'channel': or_empty(integer(0, L.MEASURE_CHANNEL)), 'band': BAND}),
    ('audio_compare', {'audio': AUDIO_PAIR, 'path': paths(2), 'align': ALIGN, **span(time(L.ANALYSIS_SECONDS))}),
    ('audio_summarize', {'audio': AUDIO_SET, 'path': paths(L.SUMMARY_SOUNDS)}),
    ('video_info', {'video': VIDEO, 'path': PATH}),
    ('video_frame', {'video': VIDEO, 'path': PATH, 'at': VIDEO_TIME, 'exact': FLAG, 'dest': dest(PNG_OUT)}),
    ('video_frames', {'video': VIDEO, 'path': PATH, 'times': or_empty(times_list(L.VIDEO_SECONDS, FRAMES_PER_CALL)),
                      **span(VIDEO_TIME), 'step': or_empty(decimal(*L.FRAME_STEP))}),
    ('video_storyboard', {'video': VIDEO, 'path': PATH, **span(VIDEO_TIME), 'count': integer(*L.STORYBOARD),
                          'dest': dest(PNG_OUT)}),
    ('video_subtitles', {'video': VIDEO, 'path': PATH, **span(VIDEO_TIME), 'track': TRACK}),
    ('video_extract_audio', {'video': VIDEO, 'path': PATH, 'track': TRACK, **span(VIDEO_TIME),
                             'format': values(('wav', 'copy')), 'dest': dest(TRACK_OUT)}),
    ('video_audio_text', {'video': VIDEO, 'path': PATH, 'track': TRACK, **span(VIDEO_TIME), 'musical': FLAG}),
    ('get_alive_parent_id', {'agents': FLAG, 'tools': FLAG}),
    ('send_message', {'target_activity_id': node('activity.is_ancestor_of_caller'), 'text': TEXT_MESSAGE,
                      'chunks': CHUNKS_MESSAGE, 'variants': VARIANTS}),
    ('finish_task', {'answer': ANSWER, 'attachments': CHUNKS_MESSAGE}),
)


def section():
    """Раздел `tools:` роли."""
    lines = ['tools:']
    for tool, arguments in RIGHTS:
        lines += [f'  - tool: {tool}', '    arguments:']
        for name, tree in arguments.items():
            lines += [f'      {name}:', '        constraint: |']
            lines += ['          ' + line for line in dump(tree).splitlines()]
    return '\n'.join(lines) + '\n'


def trees():
    """`(тул, аргумент, текст дерева)` — для стенда и песочницы."""
    return [(tool, name, dump(tree)) for tool, arguments in RIGHTS for name, tree in arguments.items()]


def render(text):
    """Роль с новым разделом `tools:` (шапка до него и проза после `---` — как были)."""
    head, rest = text.split('\ntools:\n', 1)
    _old, tail = rest.split('\n---\n', 1)
    return head + '\n' + section() + '---\n' + tail


def main(argv):
    with open(ROLE, encoding='utf-8') as stream:
        text = stream.read()
    made = render(text)
    if '--write' in argv:
        with open(ROLE, 'w', encoding='utf-8') as stream:
            stream.write(made)
        return 0
    if '--check' in argv:
        return 0 if made == text else 1
    sys.stdout.write(section())
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
