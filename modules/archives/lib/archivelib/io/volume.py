# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.io.volume — источник байтов за интерфейсом.

Весь разбор читает через VolumeStream (read/seek/tell). Реализация по умолчанию —
SingleFileVolume: bytes, готовый файловый объект или путь (открывает дверь
хоста). Тома многотомных RAR передаются списком таких источников.
"""

import io as _io

from ..exceptions import CorruptArchive
from ..host import get_host


class VolumeStream:
    """Абстрактный источник байтов архива. Минимальный контракт, которого хватает
    любому парсеру: последовательное чтение, позиционирование, текущая позиция,
    общий размер (если известен).

    Реализации обязаны быть детерминированными: тот же архив → те же байты по тем
    же смещениям. Никакого чтения из сети или времени.
    """

    def read(self, n=-1):
        """Прочитать до n байт (n<0 — до конца). Возвращает bytes."""
        raise NotImplementedError

    def seek(self, offset, whence=_io.SEEK_SET):
        """Сдвинуть курсор. Возвращает новую абсолютную позицию."""
        raise NotImplementedError

    def tell(self):
        """Текущая абсолютная позиция от начала (сквозная для склейки томов)."""
        raise NotImplementedError

    def size(self):
        """Полный размер источника в байтах, либо None если неизвестен
        (поток без перехода назад). Заявленный размер — только повод бояться,
        не индульгенция."""
        raise NotImplementedError

    @property
    def seekable(self):
        """True, если seek назад дёшев. Не-seekable источник (труба, stdin)
        меняет стратегию разбора."""
        return False

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class SingleFileVolume(VolumeStream):
    """Один файл или один готовый bytes/BytesIO. Прямая обёртка над seekable
    источником. Реализация по умолчанию."""

    __slots__ = ("_fp", "_owned", "_size")

    def __init__(self, source):
        """source: путь (str/os.PathLike), bytes, или уже открытый бинарный
        seekable файловый объект."""
        if isinstance(source, (bytes, bytearray)):
            self._fp = _io.BytesIO(bytes(source))
            self._owned = True
        elif hasattr(source, "read") and hasattr(source, "seek"):
            self._fp = source
            self._owned = False
        else:
            # путь — открывает дверь хоста; закрывать нам
            self._fp = get_host().open_read(source)
            self._owned = True

        # запомним размер (для size()); если источник не seekable — None
        try:
            cur = self._fp.tell()
            self._fp.seek(0, _io.SEEK_END)
            self._size = self._fp.tell()
            self._fp.seek(cur, _io.SEEK_SET)
        except (OSError, ValueError):
            self._size = None

    def read(self, n=-1):
        # длина приходит из заголовков архива: за пределами разумного — битьё
        try:
            return self._fp.read(n)
        except OverflowError:
            raise CorruptArchive("read size out of range: {0}".format(n))

    def seek(self, offset, whence=_io.SEEK_SET):
        # смещения приходят из заголовков архива: за пределами разумного — битьё
        try:
            return self._fp.seek(offset, whence)
        except (OverflowError, ValueError):
            raise CorruptArchive("offset out of range: {0}".format(offset))

    def tell(self):
        return self._fp.tell()

    def size(self):
        return self._size

    @property
    def seekable(self):
        try:
            return self._fp.seekable()
        except (OSError, AttributeError):
            return False

    def close(self):
        if self._owned:
            try:
                self._fp.close()
            except OSError:
                pass
