# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоковая запись на лентовую точку — тройка `fs.binary.stream_write.begin/next/finish` (арх §12: на лентовой
точке операция исполняется целиком в обёртке акта, тело не зовётся; концепт 110 «Лента как файловая система» —
любой тул, пишущий файл потоком, получает точку бесплатно).

**Как у ОС.** `begin` — открытие: `overwrite=True` обнуляет файл (`wb`), `False` — исключительное создание (`xb`,
файл есть — `FileExistsError`); файл точки появляется сразу пустым — та же дверь `feed.write`. `next` копит куски,
`finish` ставит тело целиком той же дверью перезаписи (`feed.write`, чанк с тем же хвостом-именем). Чанк неизменяем,
дверей «чанк из потока» у ядра нет, поэтому куски копятся в памяти модуля — под тем же потолком, что любая правка тела
файла точки (`[feed_io].max_edit_bytes`, дописывание и замена диапазона точки тоже держат тело целиком): больше —
`EFBIG`.

**Талон** — строка с меткой `MARK` (шаги по меченому талону обёртка не отдаёт оригиналу ядра, как шаги по талонам
томов `vdisk_watch`): номер потока под ключом соли загрузки модуля (`state.VDISK_SALT`, акт случайности в `init`) —
по одному талону другой не угадать. Поток принадлежит ленте точки: шаг из контекста, у которого эта точка — другая
лента, получает `EBADF`, как чужой или погашенный талон (существование не раскрывается). Брошенный поток снимается,
когда удалена его лента (`handlers/feed_streams.py`), и при выгрузке модуля (`state.reset`). В снимок потоки не входят:
после загрузки талон неизвестен — `EBADF`.

Шаги одного талона идут по порядку их вызова (протокол тройки последовательный — как у файла ОС, два писателя одного
хендла без своего порядка дают перемешанные куски); счётчик размера — `Atomic`, куски — `ConcurrentQueue`, гашение
талона в `finish` — одна операция словаря: из двух одновременных `finish` тело ставит ровно один."""
import hashlib

from modules.files import feed, os_errors, state
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentQueue

MARK = '\0feedstream\0'
#: Байт хеша в талоне: 128 бит, как у талонов карантина ядра.
TALON_BYTES = 16


class Stream:
    """Открытый поток: место в точке, лента точки, накопленные куски и их общий размер."""
    __slots__ = ('place', 'activity', 'pieces', 'size')

    def __init__(self, place, activity):
        self.place = place
        self.activity = activity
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
    feed.write(place, b'', overwrite)
    talon = _talon()
    state.FEED_STREAMS.set(talon, Stream(place, feed.activity_of(place)))
    return talon


def _own(talon):
    found, stream = state.FEED_STREAMS.try_get(talon)
    if not found:
        raise os_errors.bad_descriptor()
    try:
        mine = feed.activity_of(stream.place) == stream.activity
    except FileNotFoundError:
        mine = False                          # у вызывающего нет ленты — поток не его
    if not mine:
        raise os_errors.bad_descriptor()
    return stream


def next_piece(talon, data):
    """Кусок в поток → записано байт."""
    stream = _own(talon)
    previous = stream.size.add(len(data))
    if previous + len(data) > state.SETTINGS.feed_io.max_edit_bytes:
        stream.size.add(-len(data))
        raise os_errors.too_large(stream.place.path)
    stream.pieces.enqueue(data)
    return len(data)


def finish(talon):
    """Закрыть поток: тело файла точки — накопленное целиком."""
    stream = _own(talon)
    taken, _stream = state.FEED_STREAMS.try_remove(talon)
    if not taken:
        raise os_errors.bad_descriptor()      # другой `finish` того же талона успел раньше
    feed.write(stream.place, b''.join(stream.pieces.drain()), True)
    return None


def drop_activity(activity_id):
    """Лента удалена — её брошенные потоки снимаются."""
    for talon, stream in state.FEED_STREAMS.snapshot():
        if stream.activity == activity_id:
            state.FEED_STREAMS.try_remove(talon)
