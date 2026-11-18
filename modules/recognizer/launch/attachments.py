# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аргументы-вложения (ТЗ 2.3 §2.10, вердикт Р11, арх модуля справочный блок §6 п.2, арх 044 v26.53-dp/dq): значение —
видимые имена чанков, по одному на строку, либо список строк (колея разобрала список; массив нативного вызова провайдера
доходит текстом `["a", "b"]` — кавычки `"` в имени чанка невозможны, `005`). Свободный текст с `,` или `;`
разбирается на имена только после точного поиска и при однозначном разрешении частей. Префикс ленточной точки из
`[attachments].feed_point_prefixes` отрезается; иная строка со слешем — путь файловой системы, а не вложение: отказ
с советом прочитать файл тулом (путей распознаватель не разбирает). Поиск — лента и родословная в пределах комнаты,
ближайший (свежие сообщения раньше старых, своя лента раньше предков); имя сравнивается целиком. Любая строка не
разрешилась — вызов не стартует (набор атомарен). Синхронно, под замком: ядро принимает такой аргумент только чанками,
поэтому подстановка — до создания активности."""
import functools
import re

from kernel.entities.predicates import MessagePredicate, SearchOptions
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import FAIL_BUDGET, FAIL_NESTING, ParseFailure, StepBudget

PATH_SEPARATORS = ('/', '\\')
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


def resolve(ctx, activity_id, value):
    """Значение аргумента (строка или список строк) → кортеж чанков по ссылке; не разрешилось хоть одно —
    `AttachmentRefused`."""
    chunks = []
    for name, chunk in _references(ctx, activity_id, value):
        if chunk is None:
            if _is_path(name):
                raise AttachmentIsFile(name)
            raise AttachmentNotFound(name)
        chunks.append(chunk)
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


def find_by_name(ctx, activity_id, name):
    """Ближайший чанк с видимым именем `name` вверх по родословной в пределах комнаты — восходящим поиском ядра
    (`kernel_find_message_ascending_atomic`: своя лента, затем предки; свежие сообщения раньше старых) или `None`."""
    predicate = MessagePredicate(chunk_name=name)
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


def _references(ctx, activity_id, value):
    items, scalar = _items(value)
    prefixes = tuple(state.SETTINGS.attachments.feed_point_prefixes)

    def prefix_of(name):
        return next((prefix for prefix in prefixes if name.startswith(prefix)), '')

    @functools.cache
    def lookup(name):
        prefix = prefix_of(name)
        if prefix or not _is_path(name):
            return find_by_name(ctx, activity_id, name[len(prefix):])
        return None

    names = [line.strip() for item in items for line in item.split('\n') if line.strip()]
    refs = [(name, lookup(name)) for name in names]
    if scalar and any(chunk is None for _, chunk in refs):
        budget = StepBudget(_DELIMITED_LOOKUPS)
        try:
            expanded = []
            for name, chunk in refs:
                parts = _delimited(name, lookup, budget) if chunk is None else None
                expanded.extend(parts or [(name, chunk)])
            if len(names) > 1 and any(chunk is None for _, chunk in expanded):
                # Перенос после разделителя бывает частью одного списка, например «a,\nb».
                joined = _delimited(value.strip(), lookup, budget)
                if joined:
                    expanded = joined
            refs = expanded
        except ParseFailure:
            raise AttachmentListNeedsBoundaries(value) from None
    for name, chunk in refs:
        prefix = prefix_of(name)
        if prefix and chunk is None:
            raise AttachmentNotFound(name[len(prefix):])
    if not refs:
        raise AttachmentNotFound(_text(value))
    return refs


def prepare(ctx, activity_id, value):
    """Разобрать значение для автозамены: `(видимое имя, путь или None)` на позицию.

    Виртуальные пути всегда остаются ссылками на ленту, даже если чанк отсутствует.
    """
    return tuple((chunk.visible_name, None) if chunk is not None else (None, name)
                 for name, chunk in _references(ctx, activity_id, value))
