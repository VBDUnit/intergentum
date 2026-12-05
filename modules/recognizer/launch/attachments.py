# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разрешение аргументов-вложений перед созданием активности тула.

Видимое имя ищется по родословной в пределах комнаты. Абсолютный путь к ленте проверяет модуль файлов.
Остальные пути обрабатывает штатная подстановка read_binary_file.
"""
import dataclasses
import functools
import re

from kernel.entities.chunks import Chunk, TextChunk
from kernel.entities.predicates import ID_STARTS_WITH, MessagePredicate, SearchOptions
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import FAIL_BUDGET, FAIL_NESTING, ParseFailure, StepBudget

PATH_SEPARATORS = ('/', '\\')
FEED_DIRECTORY = '/mnt/attachments_in_feed_as_files'
PENDING_PREFIX = '<SYSTEM-EDITED HISTORY: ATTACHMENT PENDING #'
# Дополнительные поиски для неявного списка под замком. Явные списки этого бюджета не расходуют.
_DELIMITED_LOOKUPS = 64
_DELIMITED_PARTS = 16


def pending_placeholder(number):
    """Служебный текст ожидания; не значение, которое прислала модель."""
    return texts.text('paths.pending', prefix=PENDING_PREFIX, number=number)


def placeholder_argument(tool, arguments):
    """Отказать до автозамены и проверки пути, в том числе для заглушек из старой истории."""
    if tool is None:
        return None
    names = {argument.name for argument in tool.arguments if argument.kind == 'chunks'}
    if tool.name == 'read_binary_file':
        names.add('path')
    for name, value in arguments:
        if name not in names:
            continue
        text = _text(value)
        if PENDING_PREFIX in text or re.search(r'<pending attachment [0-9]+>', text):
            return name
    return None


class AttachmentRefused(LookupError):
    """Аргумент-вложение не разрешился; `name` — строка, как написала модель."""

    def __init__(self, name):
        super().__init__(name)
        self.name = name


class AttachmentNotFound(AttachmentRefused):
    """Вложение с таким именем не найдено в ленте и родословной внутри комнаты."""


class AttachmentIsFile(AttachmentRefused):
    """Строка — путь файловой системы, а не вложение."""


class AttachmentBadList(AttachmentRefused):
    """Список вложений записан с ошибкой: не разбирается, вложен или содержит не строки."""


class AttachmentListNeedsBoundaries(AttachmentRefused):
    """Границы неявного списка вложений нельзя определить однозначно в бюджете поиска."""


class AmbiguousAttachment(AttachmentRefused):
    """Форма аргумента допускает несколько намерений."""


@dataclasses.dataclass(frozen=True, slots=True)
class Element:
    """Исходное значение элемента и результат разрешения. Для пути результат появится после чтения."""
    source: str
    chunk: Chunk | None = None
    literal: bool = False


def empty(value):
    """Только синтаксически пустой набор, включая пустую скалярную запись."""
    if isinstance(value, str):
        return not value.strip() or re.fullmatch(r'\s*\[\s*\]\s*', value) is not None
    return isinstance(value, (tuple, list)) and not value


def _items(value):
    if isinstance(value, (list, tuple)):
        items = value
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith(('[', '{', '(')):
            # Допускаем перечисление в других скобках только с полностью заданными границами.
            if (text[0], text[-1]) in (('(', ')'), ('{', '}')) and text[1:-1].lstrip().startswith(('"', "'")):
                text = '[' + text[1:-1] + ']'
            try:
                items, end, _ = loose_json.parse(text, 0, StepBudget(2 * len(text) + 1),
                                                 state.SETTINGS.detector.max_nesting)
            except ParseFailure as error:
                if '"' in text or error.reason in (FAIL_BUDGET, FAIL_NESTING):
                    raise AttachmentBadList(value) from None
                return (value,), True           # например, настоящее имя [draft].pdf
            if text[end:].strip():
                if '"' in text:
                    raise AttachmentBadList(value)
                return (value,), True
            if not isinstance(items, list):
                raise AttachmentBadList(value)
        else:
            return (value,), True
    else:
        raise AttachmentBadList(_text(value))
    if not all(isinstance(item, str) for item in items):
        raise AttachmentBadList(_text(value))
    return items, False


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)


def find_by_name(ctx, activity_id, name, identifier=None):
    """Ближайший чанк с видимым именем `name` вверх по родословной в пределах комнаты — восходящим поиском ядра
    (`kernel_find_message_ascending_atomic`: своя лента, затем предки; свежие сообщения раньше старых) или `None`."""
    predicate = MessagePredicate(chunk_name=name, chunk_id_condition=ID_STARTS_WITH, chunk_id_value=identifier)
    found = ctx.kernel_find_message_ascending_atomic(activity_id, predicate, SearchOptions())
    return predicate.matching_chunk(found[1]) if found is not None else None


def _is_path(name):
    return any(separator in name for separator in PATH_SEPARATORS)


def _delimited(name, lookup, budget):
    """Только разбиение по одному разделителю и только на видимые вложения."""
    matches = []

    def probe(part):
        budget.charge()
        return lookup(part)

    for separator in (',', ';'):
        parts = name.split(separator, _DELIMITED_PARTS)
        if not 2 <= len(parts) <= _DELIMITED_PARTS:
            continue
        names = [part.strip() for part in parts]
        if any(not part or '\n' in part for part in names):
            continue
        resolved = []
        for part in names:
            chunk = probe(part)
            if chunk is None:
                break
            resolved.append((part, chunk))
        else:
            if matches:
                raise AttachmentListNeedsBoundaries(name)
            # Если несколько соседних частей сами образуют имя, у строки более одного прочтения.
            for start in range(len(parts) - 1):
                for end in range(start + 2, len(parts) + 1):
                    if end - start < len(parts) and probe(separator.join(parts[start:end]).strip()) is not None:
                        raise AttachmentListNeedsBoundaries(name)
            matches = resolved
    return matches


def _feed_path(name):
    path = name.replace('\\', '/')
    return path == FEED_DIRECTORY or path.startswith(FEED_DIRECTORY + '/')


def _path_form(name):
    if not _is_path(name) or '://' in name or '\n' in name:
        return False
    return (name.startswith(('/', './', '../', '\\', '.\\', '..\\')) or
            bool(re.match(r'^[A-Za-z]:[/\\]', name)) or not any(ch.isspace() for ch in name))


def _filename_like(name):
    """Имя с расширением или отдельный адрес с неясными границами."""
    return bool(re.search(r'\.[\w-]+$', name)) or _is_path(name) and not any(ch.isspace() for ch in name)


def _prose(line):
    # Конец предложения плюс слова. Точка внутри имени файла этого признака не даёт.
    return (line.endswith(('.', '!', '?', '…', '。', '！', '？')) and
            (len(line.split()) >= 2 or line.endswith(('。', '！', '？'))))


def prepare(ctx, activity_id, value, *, selected=None):
    """До любых чтений определить все элементы одного аргумента."""
    items, scalar = _items(value)

    @functools.cache
    def lookup(name, identifier=None):
        if _feed_path(name):
            chunk = None
            if ctx.kernel_module_exists_atomic('files'):
                chunk = ctx.kernel_call_module_function_atomic('files', 'feed_attachment', name, activity_id)
            if chunk is None:
                raise AttachmentNotFound(name)
            return chunk
        return find_by_name(ctx, activity_id, name, identifier) if '.' in name and not _is_path(name) else None

    def element(raw, explicit):
        name = raw.strip()
        if not name:
            raise AmbiguousAttachment(raw)
        if explicit and ('\n' in raw or '\r' in raw):
            return Element(raw, TextChunk(raw), True)
        chunk = lookup(name)
        if chunk is not None or _path_form(name):
            return Element(name, chunk)
        if _prose(name) or explicit and not re.search(r'[./\\]', name):
            return Element(raw, TextChunk(raw), True)
        raise AmbiguousAttachment(name)

    if selected is not None:
        # После ожидания чтений видимые имена могут затениться. Перепроверяем
        # доступность выбранного объекта в той же области по его исходному id.
        if scalar or tuple(items) != tuple(source for source, _ in selected):
            raise AttachmentBadList(_text(value))
        parts = []
        for source, identifier in selected:
            if identifier is None:
                parts.append(Element(source, TextChunk(source), True))
            else:
                chunk = lookup(source, identifier)
                if chunk is None or chunk.id.value != identifier:
                    raise AttachmentNotFound(source)
                parts.append(Element(source, chunk))
        return tuple(parts)
    if not scalar:
        return tuple(element(item, True) for item in items)
    if not value.strip():
        return ()
    lines = value.splitlines()
    names = [line.strip() for line in lines if line.strip()]
    if all(lookup(name) is not None for name in names):
        return tuple(Element(name, lookup(name)) for name in names)
    if len(lines) > 1 and (len(lines) > 8 or any(
            not line.strip() or line.startswith('#') or '  ' in line for line in lines)):
        raise AmbiguousAttachment(value)
    budget = StepBudget(_DELIMITED_LOOKUPS)
    parts = []
    try:
        for name in names:
            resolved = None if lookup(name) is not None else _delimited(name, lookup, budget)
            if resolved:
                parts.extend(Element(part, chunk) for part, chunk in resolved)
            else:
                parts.append(element(name, False))
    except AmbiguousAttachment:
        try:
            joined = _delimited(value.strip(), lookup, budget) if len(names) > 1 else None
        except ParseFailure:
            raise AttachmentListNeedsBoundaries(value) from None
        if not joined:
            raise
        return tuple(Element(part, chunk) for part, chunk in joined)
    except ParseFailure:
        raise AttachmentListNeedsBoundaries(value) from None
    if all(part.literal for part in parts):
        return (Element(value, TextChunk(value), True),)
    if any(part.literal for part in parts):
        raise AmbiguousAttachment(value)
    return tuple(parts)
