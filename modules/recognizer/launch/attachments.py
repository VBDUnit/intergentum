# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аргументы-вложения (ТЗ 2.3 §2.10, вердикт Р11, арх модуля справочный блок §6 п.2, арх 044 v26.53-dp/dq): значение —
видимые имена чанков, по одному на строку, либо список строк (колея разобрала список; массив нативного вызова провайдера
доходит текстом `["a", "b"]` — кавычки `"` в имени чанка невозможны, `005`). Префикс ленточной точки из
`[attachments].feed_point_prefixes` отрезается; иная строка со слешем — путь файловой системы, а не вложение: отказ
с советом прочитать файл тулом (путей распознаватель не разбирает). Поиск — лента и родословная в пределах комнаты,
ближайший (свежие сообщения раньше старых, своя лента раньше предков); имя сравнивается целиком. Любая строка не
разрешилась — вызов не стартует (набор атомарен). Синхронно, под замком: ядро принимает такой аргумент только чанками,
поэтому подстановка — до создания активности."""
import re

from kernel.entities.predicates import MessagePredicate, SearchOptions
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import FAIL_BUDGET, FAIL_NESTING, ParseFailure, StepBudget

PATH_SEPARATORS = ('/', '\\')
PENDING_PREFIX = '<SYSTEM-EDITED HISTORY: ATTACHMENT PENDING #'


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


def names_of(value):
    """Имена вложений из значения аргумента: по одному на строку или списком; префикс ленточной точки отрезан, пустые
    строки — мимо; путь файловой системы — `AttachmentIsFile`, кривой список — `AttachmentBadList`."""
    prefixes = tuple(state.SETTINGS.attachments.feed_point_prefixes)
    out = []
    for item in _items(value):
        for line in item.split('\n'):
            name = line.strip()
            prefix = next((prefix for prefix in prefixes if name.startswith(prefix)), None)
            if prefix is not None:
                name = name[len(prefix):]
            elif any(separator in name for separator in PATH_SEPARATORS):
                raise AttachmentIsFile(name)
            if name:
                out.append(name)
    return out


def resolve(ctx, activity_id, value):
    """Значение аргумента (строка или список строк) → кортеж чанков по ссылке; не разрешилось хоть одно —
    `AttachmentRefused`."""
    chunks = []
    for name in names_of(value):
        chunk = find_by_name(ctx, activity_id, name)
        if chunk is None:
            raise AttachmentNotFound(name)
        chunks.append(chunk)
    if not chunks:
        raise AttachmentNotFound(_text(value))
    return tuple(chunks)


def _items(value):
    if isinstance(value, (list, tuple)):
        items = value
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith(('[', '{')):
            try:
                items, end, _ = loose_json.parse(text, 0, StepBudget(2 * len(text) + 1),
                                                 state.SETTINGS.detector.max_nesting)
            except ParseFailure as error:
                if '"' in text or error.reason in (FAIL_BUDGET, FAIL_NESTING):
                    raise AttachmentBadList(value) from None
                return (value,)                 # например, настоящее имя [draft].pdf
            if text[end:].strip():
                if '"' in text:
                    raise AttachmentBadList(value)
                return (value,)
            if not isinstance(items, list):
                raise AttachmentBadList(value)
        else:
            return (value,)
    else:
        raise AttachmentBadList(_text(value))
    if not all(isinstance(item, str) for item in items):
        raise AttachmentBadList(_text(value))
    return items


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)


def find_by_name(ctx, activity_id, name):
    """Ближайший чанк с видимым именем `name` вверх по родословной в пределах комнаты — восходящим поиском ядра
    (`kernel_find_message_ascending_atomic`: своя лента, затем предки; свежие сообщения раньше старых) или `None`."""
    predicate = MessagePredicate(chunk_name=name)
    found = ctx.kernel_find_message_ascending_atomic(activity_id, predicate, SearchOptions())
    return predicate.matching_chunk(found[1]) if found is not None else None


def prepare(ctx, activity_id, value):
    """Разобрать значение для автозамены: `(видимое имя, путь или None)` на позицию.

    Виртуальные пути всегда остаются ссылками на ленту, даже если чанк отсутствует.
    """
    out = []
    prefixes = tuple(state.SETTINGS.attachments.feed_point_prefixes)
    for item in _items(value):
        for line in item.split('\n'):
            name = line.strip()
            if not name:
                continue
            prefix = next((prefix for prefix in prefixes if name.startswith(prefix)), None)
            if prefix is not None:
                name = name[len(prefix):]
                chunk = find_by_name(ctx, activity_id, name)
                if chunk is None:
                    raise AttachmentNotFound(name)
                out.append((chunk.visible_name, None))
            elif any(separator in name for separator in PATH_SEPARATORS):
                out.append((None, name))
            else:
                chunk = find_by_name(ctx, activity_id, name)
                out.append((chunk.visible_name, None) if chunk is not None else (None, name))
    if not out:
        raise AttachmentNotFound(_text(value))
    return tuple(out)
