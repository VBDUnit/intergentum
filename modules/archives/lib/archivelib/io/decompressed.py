# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.io.decompressed — VolumeStream поверх фильтра инфляции.

Читает сжатый источник порциями, гонит через фильтр инфляции и отдаёт
распакованные байты как обычный VolumeStream: читатель tar не знает, был ли вход
.tar или .tar.gz.

В памяти держится только окно распакованного около курсора, а не весь поток:
окно — живая память под кортизолом по факту размера, поэтому честный
многогигабайтный .tar.gz проходит потоком. Переход назад за окно разжимает поток
заново с начала: память остаётся окном, а повторную работу оплачивает фильтр
инфляции (серотонин за каждый кусок и упорство), так что метание взад-вперёд
топит само себя.
"""

import io as _io

from .volume import VolumeStream
from ..exceptions import CorruptArchive


_READ_CHUNK = 1 << 16     # 64 КиБ порции сжатого входа
_KEEP_BEHIND = 1 << 20    # сколько распакованного держим позади курсора


class DecompressedStream(VolumeStream):
    """Разворачивает сжатый VolumeStream через фильтр инфляции на лету.

    filter_factory — вызываемое без аргументов, возвращает свежий фильтр
    инфляции (с организмом процесса внутри). Свежий нужен при переходе назад за
    окно: поток разжимается заново с начала."""

    __slots__ = ("_src", "_factory", "_filter", "_hist", "_base", "_pos", "_eof",
                 "_charged", "_cre")

    def __init__(self, source_stream, filter_factory):
        self._src = source_stream
        self._factory = filter_factory
        self._filter = filter_factory()
        self._cre = self._filter._creature      # фильтр вооружён всегда
        # _hist — окно распакованного; _base — абсолютное смещение его начала;
        # _pos — абсолютный курсор чтения.
        self._hist = bytearray()
        self._base = 0
        self._pos = 0
        self._eof = False
        self._charged = 0

    # ---- память окна ----

    def _charge_window(self):
        """Догрузить кортизол до фактического размера окна — до следующего
        чтения, по факту прироста живой памяти."""
        grown = len(self._hist) - self._charged
        if grown > 0:
            self._cre.charge(grown, "inflate-window")
            self._charged += grown

    def _trim(self, anchor):
        """Отпустить распакованное далеко позади anchor (абсолютное смещение)."""
        drop = anchor - _KEEP_BEHIND - self._base
        if drop <= _KEEP_BEHIND:          # режем крупно, чтобы не двигать байты зря
            return
        if drop > len(self._hist):
            drop = len(self._hist)
        del self._hist[:drop]
        self._base += drop
        freed = min(drop, self._charged)
        self._cre.release(freed)
        self._charged -= freed

    def _restart(self):
        """Начать разжатие заново с начала источника (переход назад за окно)."""
        self._cre.stress(1, "inflate-restart")
        if self._charged:
            self._cre.release(self._charged)
        self._charged = 0
        self._hist = bytearray()
        self._base = 0
        self._eof = False
        self._src.seek(0)
        self._filter = self._factory()

    # ---- разжатие ----

    def _extend(self):
        """Дотянуть ещё распакованных байт в окно. False, если конец."""
        if self._eof:
            return False
        if self._filter.has_more:
            # выход от прошлой порции ещё не забран — сначала он
            out = self._filter.feed(b"")
            if out:
                self._hist += out
                self._charge_window()
            return True
        raw = self._src.read(_READ_CHUNK)
        if not raw:
            tail = self._filter.finish()
            self._eof = True
            if tail:
                self._hist += tail
                self._charge_window()
                return True
            return False
        out = self._filter.feed(raw)
        if out:
            self._hist += out
            self._charge_window()
        return True

    def _ensure_available(self, upto, keep_from):
        """Гарантировать, что окно доходит хотя бы до upto (или до конца потока).
        По дороге отпускаем то, что осталось далеко позади keep_from: байты от
        keep_from и дальше нужны вызывающему и не трогаются."""
        while self._base + len(self._hist) < upto and self._extend():
            self._trim(min(keep_from, self._base + len(self._hist)))

    # ---- контракт VolumeStream ----

    def read(self, n=-1):
        if n is None or n < 0:
            while self._extend():
                pass
            n = self._base + len(self._hist) - self._pos
            if n < 0:
                n = 0
        else:
            self._ensure_available(self._pos + n, self._pos)
        off = self._pos - self._base
        data = bytes(self._hist[off:off + n])
        self._pos += len(data)
        self._trim(self._pos)
        return data

    def seek(self, offset, whence=_io.SEEK_SET):
        if whence == _io.SEEK_SET:
            target = offset
        elif whence == _io.SEEK_CUR:
            target = self._pos + offset
        elif whence == _io.SEEK_END:
            while self._extend():
                self._trim(self._base + len(self._hist))
            target = self._base + len(self._hist) + offset
        else:
            raise ValueError("invalid whence")

        if target < 0:
            raise CorruptArchive("seek before start of stream")
        if target < self._base:
            self._restart()
        # цель за окном — дотянуть (seek за EOF оставит курсор за краем,
        # последующий read вернёт b'')
        if target > self._base + len(self._hist):
            self._ensure_available(target, target)
        self._pos = target
        return self._pos

    def tell(self):
        return self._pos

    def size(self):
        return None            # неизвестен заранее (потоковая инфляция)

    @property
    def seekable(self):
        return True

    def close(self):
        if self._charged:
            self._cre.release(self._charged)
            self._charged = 0
        try:
            self._src.close()
        except OSError:
            pass
