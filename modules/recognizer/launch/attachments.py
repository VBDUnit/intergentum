# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аргументы-вложения (ТЗ 2.3 §2.10, вердикт Р11, арх модуля §6 п.2): значение — видимое имя чанка, по одному на строку;
известный префикс лентовой точки (`/mnt/feed/`, `/mnt/temp/`, `/mnt/results/`) отрезается — путей распознаватель не
разбирает. Поиск — лента и родословная в пределах комнаты, ближайший (свежие сообщения раньше старых, своя лента раньше
предков); имя сравнивается целиком. Любое имя не найдено — вызов не стартует (набор атомарен). Синхронно, под замком:
ядро принимает такой аргумент только чанками, поэтому подстановка — до создания активности."""
from kernel.entities.activity import RoomActivity

FEED_POINT_PREFIXES = ('/mnt/feed/', '/mnt/temp/', '/mnt/results/')


class AttachmentNotFound(LookupError):
    """Вложение с таким именем не найдено в ленте и родословной внутри комнаты; `name` — как написала модель."""

    def __init__(self, name):
        super().__init__(name)
        self.name = name


def names_of(value):
    """Имена вложений из значения аргумента: по одному на строку, префикс лентовой точки отрезан, пустые строки — мимо."""
    out = []
    for line in value.split('\n'):
        name = line.strip()
        for prefix in FEED_POINT_PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        if name:
            out.append(name)
    return out


def resolve(ctx, activity_id, value):
    """Значение аргумента → кортеж чанков по ссылке; не найдено хоть одно — `AttachmentNotFound`."""
    feeds = _feeds(ctx, activity_id)
    chunks = []
    for name in names_of(value):
        chunk = _find(feeds, name)
        if chunk is None:
            raise AttachmentNotFound(name)
        chunks.append(chunk)
    if not chunks:
        raise AttachmentNotFound(value)
    return tuple(chunks)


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
