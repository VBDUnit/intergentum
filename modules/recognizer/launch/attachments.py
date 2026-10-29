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
from kernel.entities.activity import RoomActivity
from modules.recognizer import state
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import ParseFailure, StepBudget

PATH_SEPARATORS = ('/', '\\')
#: Список вложений — плоский: строки внутри скобок, глубже не бывает.
_LIST_NESTING = 1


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
    feeds = _feeds(ctx, activity_id)
    chunks = []
    for name in names_of(value):
        chunk = _find(feeds, name)
        if chunk is None:
            raise AttachmentNotFound(name)
        chunks.append(chunk)
    if not chunks:
        raise AttachmentNotFound(_text(value))
    return tuple(chunks)


def _items(value):
    if isinstance(value, (list, tuple)):
        items = value
    elif isinstance(value, str) and value.strip().startswith('[') and '"' in value:
        items = _array(value.strip())
    else:
        return (_text(value),)
    if not all(isinstance(item, str) for item in items):
        raise AttachmentBadList(_text(value))
    return items


def _array(text):
    # Шаг разбора — не больше двух на символ (символ и, у элемента, разделитель за ним): бюджет — из длины, не из данных.
    try:
        items, end, _ = loose_json.parse(text, 0, StepBudget(2 * len(text) + 1), _LIST_NESTING)
    except ParseFailure:
        raise AttachmentBadList(text) from None
    if not isinstance(items, list) or text[end:].strip():
        raise AttachmentBadList(text)
    return items


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)


def _feeds(ctx, activity_id):
    start = ctx.kernel_find_activity_atomic(activity_id)
    out = []
    current = start
    while current is not None and not isinstance(current, RoomActivity) and current.room_id == start.room_id:
        out.append(current)
        if current.is_root or current.emitter_id is None:
            break
        current = ctx.kernel_find_activity_atomic(current.emitter_id)
    return out


def _find(feeds, name):
    for activity in feeds:
        for index in range(activity.feed.length_atomic() - 1, -1, -1):
            message = activity.feed.get_message_at_atomic(index)
            for chunk in message.chunks_non_atomic():
                if chunk.visible_name == name:
                    return chunk
    return None
