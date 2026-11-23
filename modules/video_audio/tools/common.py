# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у тулов модуля (арх §7): разбор входа и времени, конвейер «декод → шаги → кодирование», отказы текстом.

Тулы зовут эффекторы модуля по имени (кодеки и обработчики — в пуле воркеров), сами байтов не разбирают. Вход с чужой
подсказкой (вынутое из архива приходит `application/octet-stream`) перетипизируется копией на том же блоке
(`kernel_copy_chunk_atomic`) до вызова эффекторов. Звук на выходе — в формате входа, если либа его пишет (wav, mp3),
иначе wav. Картинки (кадры, спектрограмма) — png маршрутом ядра «сырьё → png» (кодировщик привносит модуль картинок;
его нет — сырьё как есть).

Отказы по вине вызвавшего (не звук, кривой аргумент, битый файл, слишком тяжёлая задача) — текстом ответа, не
исключением (навык tools §15): исключение остаётся для поломки самого тула."""
import functools
import math

from kernel.multimodal import EffectorExecutionError, EffectorInputError, EffectorRouteError, SyncAttemptRefusedError
from modules.video_audio import formats, moment, state, texts
from modules.video_audio.effectors.common import head_of
from modules.video_audio.tools.progress import Progress

GROUP_AUDIO = 'audio'
GROUP_VIDEO = 'video'
#: Таймауты жизни по умолчанию (APPENDIX_tool_timeouts, раздел video_audio), секунды.
TIMEOUT_INFO = 300
TIMEOUT_AUDIO = 600
TIMEOUT_VIDEO = 3600
#: Сводка набора звуков (`audio_summarize`): время декода и замеров всех входов.
TIMEOUT_SET = 3600
ADDITIONAL_MESSAGES = (
    'Attachments of the feed messages are available as files at /mnt/attachments_in_feed_as_files/<your id>/ — they are not '
    'real files but attachments. Audio tools read wav, flac, mp3, aac (ADTS) and opus (ogg) and write wav and mp3: a '
    'result keeps the input format when it is one of these two, otherwise it becomes wav. Video tools read mp4, mov, '
    'mkv, webm, mpeg-ts and raw h264; frames come only from H.264 8-bit 4:2:0. There is no video encoder: video '
    'cannot be cut or re-encoded — take frames, audio and subtitles out of it instead. Every tool returns a new '
    'attachment and leaves its input as it was.',
)
META = (('auto_export_mark', ('filesystem',)), ('auto_import_mark', ('filesystem',)),
        ('additionalmessages', ADDITIONAL_MESSAGES))
_INPUT_ERRORS = {'video_audio.audio_budget': 'too_heavy', 'video_audio.unsupported_audio': 'unsupported_audio',
                 'video_audio.audio_argument': 'audio_argument', 'video_audio.malformed_audio': 'malformed_audio',
                 'video_audio.malformed_video': 'malformed_video', 'video_audio.video_argument': 'video_argument',
                 'video_audio.frame_times_required': 'frame_times_required',
                 'video_audio.frame_crop_format': 'frame_crop_format',
                 'video_audio.frame_crop_outside': 'frame_crop_outside',
                 'video_audio.frame_decode_unavailable': 'frame_decode_unavailable'}


class Refusal(Exception):
    """Отказ по вине вызвавшего: текст для агента."""


def effector_input_reason(error, *, fallback='failed'):
    """Перевести известную причину, не подставляя исходный текст ошибки."""
    return texts.text(_INPUT_ERRORS.get(error.text, fallback))


def refusing(body):
    """Обёртка тела тула: отказы и ошибки входа — текстом ответа."""
    @functools.wraps(body)
    async def wrapped(**arguments):
        try:
            return await body(**arguments)
        except Refusal as refusal:
            return str(refusal)
        except EffectorInputError as error:
            return effector_input_reason(error)
        except EffectorExecutionError:
            return texts.text('failed')
        except ValueError as error:
            return texts.text('bad_argument', error=error)
    return wrapped


def single(chunks, argument):
    if not chunks or len(chunks) != 1:
        raise Refusal(texts.text('one_chunk', argument=argument, count=len(chunks or ())))
    return chunks[0]


def several(chunks, argument):
    if not chunks or len(chunks) < 2:
        raise Refusal(texts.text('two_or_more', argument=argument, count=len(chunks or ())))
    return list(chunks)


def effector(name):
    return state.CTX.kernel_get_effector_atomic(name)


async def invoke(name, input=None, parameters=None):
    operation = effector(name).invoke_async(input, parameters)
    if name.startswith('decoder_') or name == 'converter_audio_window':
        phase = 'progress_decode'
    elif name.startswith('encoder_'):
        phase = 'progress_encode'
    elif 'spectrogram' in name or 'spectrum' in name or name == 'analyzer_audio_partials':
        phase = 'progress_spectrum'
    elif 'keyframes' in name:
        phase = 'progress_frames'
    else:
        phase = 'progress_process'
    return await Progress().run(operation, phase)


def typed(chunk, fmt):
    """Чанк с подсказкой своего формата по байтам (копия на том же блоке; байты не читаются)."""
    if (chunk.type_hint or '').casefold() == fmt.hint:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)


async def _head(chunk):
    try:
        return head_of(chunk)
    except SyncAttemptRefusedError:                     # шапка не в памяти — дочитать асинхронно
        return bytes(await chunk.read_async(0, min(chunk.size, formats.HEAD)))


async def audio_kind(chunk):
    """`'raw'` или `Format` закодированного звука по байтам; не звук — отказ."""
    if formats.is_pcm_hint(chunk.type_hint):
        return 'raw'
    fmt = formats.audio_format(await _head(chunk))
    if fmt is None:
        raise Refusal(texts.text('not_audio', name=chunk.visible_name))
    return fmt


async def video_kind(chunk):
    fmt = formats.video_format(await _head(chunk))
    if fmt is None:
        raise Refusal(texts.text('not_video', name=chunk.visible_name))
    return fmt


async def video_input(chunks, path='', argument='video'):
    chunk = await source(chunks, path, argument)
    return typed(chunk, await video_kind(chunk))


async def raw_of(chunk, fmt=None):
    """Звук → `(сырой чанк, формат входа или 'raw')`."""
    fmt = fmt or await audio_kind(chunk)
    if fmt == 'raw':
        return chunk, fmt
    return await invoke(f'decoder_audio_{fmt.name}', typed(chunk, fmt)), fmt


async def audio_window(chunk, parameters, *, limit_ms=-1.0):
    fmt = await audio_kind(chunk)
    if limit_ms < 0 and not parameters['from_ms'] and parameters['to_ms'] < 0:
        return await raw_of(chunk, fmt)
    if fmt != 'raw':
        chunk = typed(chunk, fmt)
    return await invoke('converter_audio_window', chunk, parameters | {'limit_ms': limit_ms}), fmt


def output_name(source, wanted=None):
    """Имя формата результата: заказанный, иначе формат входа, если либа его пишет, иначе wav."""
    if wanted:
        return wanted
    name = source.name if isinstance(source, formats.Format) else None
    return name if name in ('wav', 'mpeg') else 'wav'


async def encode(raw, source, wanted=None, parameters=None):
    return await invoke(f'encoder_audio_{output_name(source, wanted)}', raw, parameters)


async def apply(chunk, steps, others=()):
    """Звук → шаги `processor_audio_apply` → закодированный звук в формате входа."""
    raw, fmt = await raw_of(chunk)
    inputs = [raw] + [(await raw_of(other))[0] for other in others]
    made = await invoke('processor_audio_apply', inputs if others else raw, {'steps': steps})
    return await encode(made, fmt)


def png_route():
    try:
        return state.CTX.kernel_find_route_non_atomic('image/bgra8', 'image/png')
    except EffectorRouteError:
        return None


async def png_or_raw(raw):
    """Сырьё картинки → png маршрутом ядра (кодировщик — модуля картинок); маршрута нет — сырьё как есть."""
    route = png_route()
    if route is None:
        return raw
    return await state.CTX.kernel_build_chain_atomic(route.names).run_async(raw)


# --- аргументы ---

def seconds(value, name, default=None):
    """Время: секунды числом или `чч:мм:сс.доли` / `мм:сс.доли`; пусто — `default`. Разбор — `moment.parse_seconds`, тот же,
    что у утверждения права `video_audio.time_in_range`."""
    try:
        found = moment.parse_seconds(value)
    except moment.MomentError as error:
        raise ValueError(f'{name}: {error}') from None
    return default if found is None else found


def milliseconds(value, name, default=None):
    """Время аргумента (секунды или `чч:мм:сс.доли`) в миллисекундах; пусто — `default`."""
    found = seconds(value, name, default)
    return None if found is None else found * 1000.0


def fragment(from_, to):
    """Фрагмент `from`…`to` → параметры эффекторов `{from_ms, to_ms}` (`to_ms = -1` — до конца)."""
    start = milliseconds(from_, 'from', 0.0)
    end = milliseconds(to, 'to')
    if end is not None and end <= start:
        raise ValueError(f'to must be after from: {from_!r} .. {to!r}')
    return {'from_ms': start, 'to_ms': -1.0 if end is None else end}


def number(value, name, minimum=None, maximum=None, default=None):
    text = (value or '').strip()
    if not text:
        if default is None:
            raise ValueError(f'{name} is required')
        return default
    try:
        result = float(text)
    except ValueError as error:
        raise ValueError(f'{name}: a number is expected, got {value!r}') from error
    if not math.isfinite(result):                       # nan проходит любые сравнения диапазона
        raise ValueError(f'{name}: a finite number is expected, got {value!r}')
    if minimum is not None and result < minimum or maximum is not None and result > maximum:
        raise ValueError(f'{name}: {minimum}..{maximum}, got {value!r}')
    return result


def flag(value, name, default=False):
    text = (value or '').strip().casefold()
    if not text:
        return default
    if text in ('true', 'yes', '1', 'on'):
        return True
    if text in ('false', 'no', '0', 'off'):
        return False
    raise ValueError(f'{name}: true or false, got {value!r}')


def clock(value):
    """Секунды → `ч:мм:сс.мс`."""
    sign = '-' if value < 0 else ''
    millis = int(round(abs(value) * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    return f'{sign}{hours}:{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}'


def text(ru, en):
    return {'ru': ru, 'en': en}


def descriptor(name, description, arguments, *, group, timeout):
    return dict(name=name, description=description, arguments=tuple(arguments), group=group, external=True,
                meta=META, required=False, default_timeout=timeout)


# --- вход и выход: вложение или файл (решение владельца 02.11; дверь к файлам — модуль файлов, решение 09.11) ---

def _given(value):
    return bool(value) if not isinstance(value, str) else bool(value.strip())


async def source(chunks, path, argument):
    """Вход тула: вложение в `argument` или файл `path` (ровно одно); файл читает модуль файлов (`files.read`)."""
    from modules.video_audio.tools import files
    if _given(chunks) == _given(path):
        raise Refusal(texts.text('path_or_attachment', argument=argument))
    if _given(chunks):
        return single(chunks, argument)
    try:
        return await files.read(path.strip())
    except files.FileRefusal as refusal:
        raise Refusal(str(refusal)) from None


async def sources(chunks, path, argument):
    """Несколько входов: вложения или файлы — путь на строку."""
    from modules.video_audio.tools import files
    if _given(chunks) == _given(path):
        raise Refusal(texts.text('path_or_attachment', argument=argument))
    if _given(chunks):
        return several(chunks, argument)
    made = []
    for line in path.splitlines():
        if line.strip():
            try:
                made.append(await files.read(line.strip()))
            except files.FileRefusal as refusal:
                raise Refusal(str(refusal)) from None
    return several(made, 'path')


async def deliver(chunk, dest):
    """Выход тула: без `dest` — вложение; с `dest` — файл модулем файлов (`files.write`), в ответ — что записано."""
    from modules.video_audio.tools import files
    if not _given(dest):
        return chunk
    try:
        await files.write(chunk, dest.strip())
    except files.FileRefusal as error:
        raise Refusal(str(error)) from None
    return texts.text('written', path=dest.strip(), size=chunk.size)

