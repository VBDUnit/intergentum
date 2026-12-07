# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у тулов трёхмерной графики (арх §7.0): какая сцена, имя результата, отказы текстом, вызов эффекторов.

- **`scene` — текстом** (арх §7.0): полный ID указывает на конкретное вложение. Короткое видимое имя ищется по ленте тула и
  выше по родословной (`MessagePredicate(chunk_name=…)`, навык modules §6а; свежее раньше старого — то есть последняя
  версия сцены); со слешем — путь к файлу: публичной функцией модуля файлов по обязательной процедуре
  (навык modules, pitfalls §0в). Тип — по байтам, не по
  подсказке (pitfalls «подсказка типа — не тип»): эффекторам — копия чанка с подсказкой своего формата.
- **Результат-сцена или кадр — с коротким видимым именем**: хвост id — имя источника (без приписки ядра ` (N)`) и
  слово операции; уникальность в ленте держит ядро (` (N)`, арх 005).
- **Тело тула либу не зовёт** (арх §7.0): работа — эффекторами модуля в пуле.
- **Отказы по вине вызвавшего** (нет сцены, не сцена, кривой аргумент, непосильная сцена) — текстом ответа, не
  исключением (навык tools §15); исключение — поломка тела."""
import functools

from kernel.entities.chunks import BinaryChunk, binary_attachment_reference_value
from kernel.entities.identifiers import ChunkId, check_custom_tail, new_identifier_with_custom_tail
from kernel.entities.predicates import MessagePredicate, SearchOptions
from kernel.modules.model import FUNCTION_ASYNC
from kernel.multimodal import EffectorExecutionError, EffectorInputError
from kernel.workers.errors import RemoteLeaseExpiredError, RemoteTaskTimeoutError
from modules.graphics3d.effectors.common import HEAVY_MARK
from modules.graphics3d import formats, measure, state, texts

GROUP_OBJECTS = 'scene_objects'
GROUP_VIEW = 'scene_view'
GROUP_IO = 'scene_io'
#: Таймаут жизни тулов первого захода по умолчанию, секунды (`APPENDIX_tool_timeouts`, раздел graphics3d;
#: оператор переопределяет в `[tool_timeouts]`).
DEFAULT_TIMEOUT = 120
#: Общая инструкция семейства (навык tools §5, `additionalmessages`): цикл агента и оси — до работы, а не отказом.
ADDITIONAL_MESSAGES = (
    'Copy the full scene attachment ID from the intended branch, or supply an explicit file path. Chain dependent edits '
    'through their returned attachments. Edits from the same input produce independent versions. '
    'If unsure, inspect its inventory with get_scene_info (faces=false). Read the report and choose a '
    'measurement or view for the property you need to verify. Z is up, lengths are scene units, '
    'object rotations are Euler XYZ in radians.',
)
#: Метки потоков (арх §7.0): путь и сам факт чтения уходят наружу, прочитанное пришло извне.
META = (('auto_export_mark', ('filesystem',)), ('auto_import_mark', ('filesystem',)),
        ('additionalmessages', ADDITIONAL_MESSAGES))
FILES = 'files'
#: Отчёт кодека в мете результата (`effectors.codecs.REPORT_KEY`).
REPORT_KEY = 'graphics3d.report'
READ_BINARY = 'read_binary_file_pf_async'
class Refusal(Exception):
    """Отказ по вине вызвавшего: текст для агента."""


def descriptor(name, description, arguments, *, group, timeout=DEFAULT_TIMEOUT):
    return dict(name=name, description=description, arguments=tuple(arguments), group=group, external=True,
                meta=META, required=False, default_timeout=timeout)


def refusing(body, *, scene_edit=False):
    """Обёртка тела тула: отказы и ошибки входа — текстом ответа."""
    @functools.wraps(body)
    async def wrapped(**arguments):
        try:
            return await body(**arguments)
        except Refusal as refusal:
            reason = str(refusal)
        except EffectorExecutionError as error:
            cause = error.__cause__
            if scene_edit and isinstance(cause, (RemoteTaskTimeoutError, RemoteLeaseExpiredError)):
                reason = texts.text('edit_deadline', detail=str(cause))
            else:
                reason = effector_failure(error)
        except ValueError as error:
            reason = texts.text('bad_argument', error=error)
        if scene_edit:
            source = arguments.get('scene') or arguments.get('filepath')
            return texts.text('edit_refused', scene=source, reason=reason)
        return reason
    return wrapped


editing = functools.partial(refusing, scene_edit=True)


def effector_failure(error):
    """Ошибка эффектора словами: отказ входа (`EffectorInputError`) — его чистый текст, непосильное — «слишком
    тяжело» на языке системы; иное — поломка эффектора (её уже доложило ядро), агенту — «не удалось»."""
    if isinstance(error, EffectorInputError):
        if error.text.startswith(HEAVY_MARK):
            return texts.text('too_heavy') + '\n' + error.text[len(HEAVY_MARK):]
        return error.text
    return texts.text('failed', error=str(error))


def effector(name):
    return state.CTX.kernel_get_effector_atomic(name)


def choice(value, choices, argument):
    """Значение-перечень (заглавными, как у Blender): регистр не важен; чужое — отказ с перечнем."""
    word = str(value).strip().upper()
    if word not in choices:
        raise Refusal(texts.text('one_of', argument=argument, choices=', '.join(choices), value=value))
    return word


def is_path(text):
    return ('/' in text or '\\' in text) and binary_attachment_reference_value(text) is None


async def scene_chunk(scene, *, allow_exchange=False):
    """Аргумент `scene` → `(чанк с подсказкой своего формата, формат)`; не сцена или не нашлась — отказ словами."""
    text = (scene or '').strip()
    if not text:
        raise Refusal(texts.text('no_scene'))
    if is_path(text):
        chunk = await file_chunk(text)
        chunk = _with_name(chunk, text)
    else:
        chunk = await _attachment(text)
    fmt = await measure.recognize_async(chunk)
    if fmt is None or fmt is formats.UNDECIDED or fmt not in formats.MODELS:
        raise Refusal(texts.text('not_scene', name=text))
    if fmt.exchange_only and not allow_exchange:
        raise Refusal(texts.text('exchange_scene', name=text, format=fmt.title))
    return typed(chunk, fmt), fmt


async def file_or_attachment(text):
    """Не сцена — файл или вложение как есть (картинка текстуры): `(чанк, None)`; не нашлось — отказ словами."""
    text = (text or '').strip()
    if is_path(text):
        return _with_name(await file_chunk(text), text), None
    return await _attachment(text), None


async def _attachment(name):
    """Вложение по полному ID или короткому видимому имени в области родословной тула."""
    ctx = state.CTX
    activity = ctx.kernel_get_current_activity_atomic()
    reference = binary_attachment_reference_value(name)
    if reference is not None:
        result = ctx.kernel_resolve_binary_chunk_atomic(activity.id, reference)
        if result.ambiguous:
            raise Refusal(texts.text('ambiguous_id', name=name))
        if result.chunk is None:
            raise Refusal(texts.text('missing_id', name=name))
        return result.chunk
    predicate = MessagePredicate(chunk_name=name)
    found = ctx.kernel_find_message_ascending_atomic(activity.id, predicate, SearchOptions())
    chunk = predicate.matching_chunk(found[1]) if found is not None else None
    if chunk is None:
        raise Refusal(texts.text('not_found', name=name))
    return chunk


async def file_chunk(path):
    """Маршрутизация, канонизация и гейты — одной публичной дверью files (060 §9).

    Ошибка files не повод пробовать ядро: это обошло бы запрет реальных дисков и виртуальные пути на Windows.
    Без files сохранено самостоятельное чтение настоящего абсолютного пути (у 3D нет жёстких зависимостей).
    """
    ctx = state.CTX
    extension = path.rsplit('.', 1)[-1].lower() if '.' in path.rsplit('/', 1)[-1] else 'bin'
    try:
        if ctx.kernel_module_exists_atomic(FILES):
            functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(FILES)}
            found = functions.get(READ_BINARY)
            if found is None or found.function_class != FUNCTION_ASYNC:
                raise Refusal(texts.text('no_file', path=path, error='files.read_binary_file_pf_async is unavailable'))
            return await ctx.kernel_call_module_function_async(FILES, READ_BINARY, path)
        return await ctx.kernel_create_binary_chunk_from_file_async(path, extension=extension, want_cold=True)
    except OSError as error:
        raise Refusal(texts.text('no_file', path=path, error=error.strerror or error)) from error


def _with_name(chunk, path):
    """Чанк файла по пути — с видимым именем файла (`kit.obj`, а не длинный id): копия на том же блоке; имя, которое
    ядро не принимает, — чанк как есть."""
    base = path.replace('\\', '/').rsplit('/', 1)[-1]
    tail = base.rsplit('.', 1)[0] if '.' in base else base
    try:
        check_custom_tail(tail)                 # имя, негодное в хвост (арх 005), — чанк как есть
    except ValueError:
        return chunk
    identifier = new_identifier_with_custom_tail(ChunkId, tail)
    return state.CTX.kernel_copy_chunk_atomic(chunk, identifier=identifier)


def typed(chunk, fmt):
    """Чанк с подсказкой своего формата по байтам — копия на том же блоке (`kernel_copy_chunk_atomic`): эффекторы
    принимают вход по подсказке, а у вынутого из архива или пришедшего с чужой подсказкой она другая."""
    if (chunk.type_hint or '').casefold() == fmt.hint:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)


def stem(chunk, scene):
    """Имя источника для имени результата: хвост id без приписки ядра ` (N)` и без расширения; у файла по пути —
    имя файла без расширения; у чанка без своего хвоста — `scene`."""
    if is_path(scene):
        base = scene.replace('\\', '/').rsplit('/', 1)[-1]
        return base.rsplit('.', 1)[0] if '.' in base else base
    tail = chunk.custom_tail if chunk.identifier_generated else None
    if not tail:
        return 'scene'
    head, mark, number = tail.rpartition(' (')
    if mark and number.endswith(')') and number[:-1].isdigit():
        tail = head
    return tail


def named(chunk, tail):
    """Результат с коротким хвостом имени — копия на том же блоке байт; хвост, который ядро не принимает (длина,
    запретные знаки), — отказ словами (имя сцены задаёт агент)."""
    if not isinstance(chunk, BinaryChunk):
        return chunk
    try:
        check_custom_tail(tail)                 # имя, негодное в хвост (арх 005), — отказ с причиной ядра
    except ValueError as error:
        raise Refusal(texts.text('bad_name', name=tail, error=error)) from error
    identifier = new_identifier_with_custom_tail(ChunkId, tail)
    return state.CTX.kernel_copy_chunk_atomic(chunk, identifier=identifier)


def changed_text(scene):
    """The receiving feed assigns the attachment name after this tool returns."""
    return texts.text('changed', scene=scene)


def visible(chunk):
    return str(getattr(chunk, 'visible_name', '') or '')


def vector(text, argument):
    """Вектор `[x, y, z]` из аргумента (скобки по желанию, числа через запятую или пробел); не три числа — отказ."""
    raw = str(text).strip()
    if raw.startswith('[') and raw.endswith(']'):
        raw = raw[1:-1]
    parts = [part for part in raw.replace(',', ' ').split() if part]
    try:
        values = [float(part) for part in parts]
    except ValueError:
        values = []
    if len(values) != 3 or not all(value == value and abs(value) != float('inf') for value in values):
        raise Refusal(texts.text('bad_argument', error=f'{argument}: three numbers [x, y, z], got {text!r}'))
    return values


def key_values(text, allowed, argument):
    """Строки `ключ: значение` → словарь строк; незнакомый ключ или строка без двоеточия — отказ с перечнем ключей."""
    out = {}
    for line in str(text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        key, mark, value = line.partition(':')
        key = key.strip()
        if not mark or key not in allowed:
            raise Refusal(texts.text('bad_argument', error=f'{argument}: lines «key: value» with keys '
                                                           f'{", ".join(allowed)}; got {line!r}'))
        out[key] = value.strip()
    return out


def _loose(word):
    """Значение параметра словами: true/false, число, список `[a, b, c]` чисел или слов, иначе строка (кавычки
    снимаются). Разбор свой, без JSON (плашка п.5)."""
    raw = word.strip()
    low = raw.lower()
    if low in ('true', 'false'):
        return low == 'true'
    if low in ('none', 'null', ''):
        return None
    if raw.startswith('[') and raw.endswith(']'):
        return [_loose(part) for part in raw[1:-1].split(',') if part.strip()]
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in '"\'':
        return raw[1:-1]
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        value = float(raw)
    except ValueError:
        return raw
    if value != value or abs(value) == float('inf'):
        raise Refusal(texts.text('bad_argument', error=f'not a finite number: {word!r}'))
    return value


def parameters(text, argument):
    """Строки `ключ: значение` (ключи — как у Blender) → словарь с типами значений; строка без двоеточия — отказ."""
    out = {}
    for line in str(text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        key, mark, value = line.partition(':')
        key = key.strip()
        if not mark or not key.replace('_', '').isalnum():
            raise Refusal(texts.text('bad_argument', error=f'{argument}: lines «key: value», got {line!r}'))
        out[key] = _loose(value)
    return out


async def m3d_of(chunk, fmt):
    """Сцена-чанк любого 3D-формата → чанк `.m3d` (свой формат — как есть, чужой — декодером модуля в осях масок)."""
    if fmt is formats.M3D:
        return chunk
    return await effector(f'decoder_model_{fmt.name}').invoke_async(chunk)


def report_text(chunk):
    """Отчёт кодека из меты результата словами (`graphics3d.report`: текст масок и предупреждения либы)."""
    found, value = chunk.meta.find_visible(REPORT_KEY)
    if not found or not isinstance(value, dict):
        return []
    lines = [line for line in str(value.get('text') or '').splitlines() if line.strip()]
    return [f'warning: {line}' for line in value.get('warnings') or ()] + lines


def whole(text, default, argument, low, high):
    if text is None or str(text).strip() == '':
        value = int(default)
    else:
        try:
            value = int(str(text).strip())
        except ValueError:
            raise Refusal(texts.text('bad_argument', error=f'{argument}: a whole number, got {text!r}')) from None
    if not low <= value <= high:
        raise Refusal(texts.text('bad_argument', error=f'{argument}: from {low} to {high}, got {value}'))
    return value
