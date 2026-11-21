# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Талон потока принадлежит текущей активности. Данные становятся файлом только на finish.

Прерванный поток удаляется при завершении активности и не попадает в снимок.
Шаги одного потока вызываются последовательно, как у файлового дескриптора.
"""
import hashlib

from modules.files import feed, os_errors, state
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentQueue

MARK = '\0feedstream\0'
#: Байт хеша в талоне: 128 бит, как у талонов карантина ядра.
TALON_BYTES = 16


class Stream:
    """Открытый поток: место в точке, лента точки, накопленные куски и их общий размер."""
    __slots__ = ('place', 'activity', 'overwrite', 'pieces', 'size')

    def __init__(self, place, activity, overwrite):
        self.place = place
        self.activity = activity
        self.overwrite = overwrite
        self.pieces = ConcurrentQueue('files.feed_stream.pieces')
        self.size = Atomic(0)


def is_marked(value):
    return isinstance(value, str) and value.startswith(MARK)


def _talon():
    number = state.FEED_STREAM_NUMBERS.increment()
    digest = hashlib.blake2b(str(number).encode('ascii'), key=state.VDISK_SALT.encode('ascii'),
                             digest_size=TALON_BYTES)
    return MARK + digest.hexdigest()


def begin(place, overwrite):
    """Открыть поток записи файла точки → талон."""
    activity = feed.writable(place, create=True)
    feed.chunk_identifier(place.name, place.path)
    if (not place.draft or not overwrite) and feed.find(place, activity) is not None:
        raise os_errors.exists(place.path)
    talon = _talon()
    state.FEED_STREAMS.set(talon, Stream(place, activity, overwrite))
    return talon


def _own(talon):
    found, stream = state.FEED_STREAMS.try_get(talon)
    if not found:
        raise os_errors.bad_descriptor()
    if stream.activity != feed.current_activity():
        raise os_errors.bad_descriptor()
    return stream


def next_piece(talon, data):
    """Кусок в поток → записано байт."""
    stream = _own(talon)
    previous = stream.size.add(len(data))
    if previous + len(data) > state.SETTINGS.feed_io.max_edit_bytes:
        state.FEED_STREAMS.try_remove(talon)
        raise os_errors.too_large(stream.place.path)
    stream.pieces.enqueue(data)
    return len(data)


def finish(talon):
    """Закрыть поток: тело файла точки — накопленное целиком."""
    stream = _own(talon)
    taken, _stream = state.FEED_STREAMS.try_remove(talon)
    if not taken:
        raise os_errors.bad_descriptor()      # другой `finish` того же талона успел раньше
    feed.write(stream.place, b''.join(stream.pieces.drain()), stream.overwrite)
    return None


def drop_activity(activity_id):
    """Лента удалена — её брошенные потоки снимаются."""
    for talon, stream in state.FEED_STREAMS.snapshot():
        if stream.activity == activity_id:
            state.FEED_STREAMS.try_remove(talon)
