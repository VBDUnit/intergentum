# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.inflate — потоковые фильтры распаковки gz / bz2 / xz / ZIP-LZMA.

Каждый фильтр оборачивает декомпрессор стандартной библиотеки (zlib, bz2,
lzma) и отвечает за две вещи:
  * память: выход производится кусками не больше _PIECE байт, и под каждый
    кусок кортизол поднимается ДО того, как декомпрессор его выдаст. Одна порция
    сжатого входа bzip2 или xz способна развернуться в гигабайты; без кусков
    этот объём появился бы в памяти раньше всякой проверки;
  * коэффициент сжатия как страх перед странным: выход, во много раз больший
    входа, правдоподобен лишь до известной степени. Накопленный коэффициент
    потока до порога молчит, выше — каждый КиБ выхода дорожает квадратично по
    тому, во сколько раз порог превышен.
Сами декомпрессоры написаны на C; питон здесь только режет выход и считает.
"""

import bz2
import lzma
import zlib

from .pipeline import Filter
from ..exceptions import CorruptArchive, UnsupportedFeature
from ..veg import KIB_SHIFT

# Порог накопленного коэффициента сжатия потока. Честные данные: текст и логи
# 3–50, дампы с нулями — до ~1000 (предел deflate ~1032). Выше начинается
# странное: xz и bzip2 на нулях дают 10^4–10^6, ровно как бомбы.
_RATIO_R0 = 1000

# Кусок выхода, под который кортизол поднимается заранее.
_PIECE = 1 << 20

# Сколько выхода один вызов feed отдаёт самое большее. Порция сжатого входа
# bzip2 или xz на нулях разворачивается в гигабайты; остальное декомпрессор
# держит у себя и отдаёт следующими вызовами (has_more), так что живая память
# остаётся порцией, а не всем разворотом.
_FEED_OUT = 4 * _PIECE

_ERRORS = (OSError, EOFError, ValueError, zlib.error, lzma.LZMAError)


class _InflateBase(Filter):
    """Общая механика: выход кусками под предварительным кортизолом."""

    def __init__(self, creature=None, ratio_r0=_RATIO_R0):
        super().__init__(creature)
        self._r0 = ratio_r0
        self._in_total = 0
        self._out_total = 0
        self._more = False
        self._dec = self._make_decompressor()

    def _make_decompressor(self):
        raise NotImplementedError

    def _piece(self, data):
        """Выдать не больше _PIECE байт выхода, скормив data (может быть пусто)."""
        raise NotImplementedError

    def _pending(self, last_len):
        """Остался ли выход без нового входа."""
        raise NotImplementedError

    @property
    def has_more(self):
        """Остался выход от уже скормленного входа: забрать его feed(b"")
        прежде, чем кормить новым."""
        return self._more

    def feed(self, chunk):
        if not chunk and not self._more:
            return b""
        cre = self._creature
        parts = []
        held = 0
        produced = 0
        data = chunk
        self._more = False
        try:
            while True:
                cre.charge(_PIECE, "inflate-piece")
                held += _PIECE
                try:
                    out = self._piece(data)
                except _ERRORS as e:
                    raise CorruptArchive("decompression error: {0}".format(e))
                self._charge(len(data), len(out))
                data = b""
                if out:
                    parts.append(out)
                    produced += len(out)
                if not self._pending(len(out)):
                    break
                if produced >= _FEED_OUT:
                    self._more = True
                    break
        finally:
            if held:
                cre.release(held)
        return b"".join(parts)

    def finish(self):
        cre = self._creature
        cre.charge(_PIECE, "inflate-piece")
        try:
            try:
                out = self._tail_flush()
            except _ERRORS as e:
                raise CorruptArchive("decompression error at end of stream: {0}".format(e))
        finally:
            cre.release(_PIECE)
        if out:
            self._charge(0, len(out))
        if self._REQUIRE_END and not self._ended():
            # поток кончился раньше своего маркера конца: молча отдать обрезок нельзя
            raise CorruptArchive("compressed stream is truncated")
        return out

    # контейнерные потоки (gzip, bzip2, xz) обязаны дойти до маркера конца;
    # за ним допускается следующий поток того же формата или нулевое выравнивание
    _REQUIRE_END = True
    _MAGIC = None

    def _ended(self):
        return self._dec is not None and self._dec.eof

    def _tail_flush(self):
        return b""

    def _after_end(self, data):
        """Вход после конца потока. Вернуть данные для нового потока или None."""
        rest = self._unused() + data
        if not rest:
            return None
        magic = self._MAGIC
        if magic is not None and (rest.startswith(magic) or magic.startswith(rest)):
            self._dec = self._make_decompressor()
            self._reset_tail()
            return rest
        if magic is None or not rest.strip(b"\0"):
            return None              # хвост сырого deflate или нулевое выравнивание
        raise CorruptArchive("data after end of compressed stream")

    def _unused(self):
        """Недоеденное декомпрессором после конца (отдаётся один раз)."""
        if self._unused_taken:
            return b""
        self._unused_taken = True
        return self._dec.unused_data

    def _reset_tail(self):
        self._unused_taken = False

    def _charge(self, in_len, out_len):
        # За объём выданных байт платит формат при выдаче члена; здесь — частота
        # кусков и страх перед коэффициентом сжатия (его формат не видит).
        cre = self._creature
        account = getattr(cre, "account_inflate_output", None)
        if account is not None:
            account(out_len)
        self._in_total += in_len
        self._out_total += out_len
        cre.stress(1, "inflate-chunk")
        k = self._out_total // (max(self._in_total, 1) * self._r0)
        if k and out_len:
            # выход куска не больше _PIECE, k — накопленное превышение порога:
            # числа малые, расчёт цены бомбой не станет
            cre.stress(((out_len >> KIB_SHIFT) + 1) * k * k, "inflate-ratio")

    def _output_size(self):
        limit = getattr(self._creature, "limit_inflate_output", None)
        return _PIECE if limit is None else limit(_PIECE)


class _ZlibInflate(_InflateBase):
    """zlib: недоеденный вход возвращается в unconsumed_tail."""

    def __init__(self, creature=None, ratio_r0=_RATIO_R0):
        self._tail = b""
        self._unused_taken = False
        super().__init__(creature, ratio_r0)

    def _reset_tail(self):
        self._tail = b""
        self._unused_taken = False

    def _piece(self, data):
        if self._dec.eof:
            data = self._after_end(data)
            if data is None:
                return b""
        buf = self._tail + data if self._tail else data
        out = self._dec.decompress(buf, self._output_size())
        self._tail = self._dec.unconsumed_tail
        return out

    def _pending(self, last_len):
        if self._dec.eof:
            return bool(self._dec.unused_data) and not self._unused_taken
        return bool(self._tail) or last_len >= _PIECE

    def _tail_flush(self):
        if self._dec.eof:
            return b""
        if getattr(self._creature, "limit_inflate_output", None) is not None:
            # В отличие от decompress, размер у flush — только исходная
            # ёмкость буфера. Для ограниченного чтения нужен предел выхода.
            return self._dec.decompress(b"", self._output_size())
        return self._dec.flush(_PIECE)


class GzipInflate(_ZlibInflate):
    name = "gzip"
    _MAGIC = b"\x1f\x8b"

    def _make_decompressor(self):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)   # с обёрткой gzip


class DeflateInflate(_ZlibInflate):
    name = "deflate"
    _MAGIC = None          # сырой deflate (ZIP, метод 8): хвост за концом игнорируется

    def _make_decompressor(self):
        return zlib.decompressobj(-zlib.MAX_WBITS)


class _BufferedInflate(_InflateBase):
    """bz2/lzma: декомпрессор держит недоеденный вход сам, needs_input — флаг."""

    def __init__(self, creature=None, ratio_r0=_RATIO_R0):
        self._unused_taken = False
        super().__init__(creature, ratio_r0)

    def _piece(self, data):
        if self._dec.eof:
            data = self._after_end(data)
            if data is None:
                return b""
        return self._dec.decompress(data, self._output_size())

    def _pending(self, last_len):
        if self._dec.eof:
            return bool(self._dec.unused_data) and not self._unused_taken
        return not self._dec.needs_input


class Bzip2Inflate(_BufferedInflate):
    name = "bzip2"
    _MAGIC = b"BZh"

    def _make_decompressor(self):
        return bz2.BZ2Decompressor()


class XzInflate(_BufferedInflate):
    name = "xz"
    _MAGIC = b"\xfd7zXZ\x00"

    def _make_decompressor(self):
        return lzma.LZMADecompressor()


class ZipLzmaInflate(_BufferedInflate):
    """ZIP, метод 14 (LZMA). Не контейнер xz: впереди 4 байта (версия и длина
    свойств) и 5 байт свойств LZMA (байт lc/lp/pb и размер словаря u32 LE), затем
    сырой поток LZMA1. Маркер конца у него необязателен."""

    name = "zip-lzma"
    _REQUIRE_END = False

    def _make_decompressor(self):
        self._hdr = bytearray()
        return None

    def _piece(self, data):
        if self._dec is None:
            self._hdr += data
            if len(self._hdr) < 9:
                return b""
            props = self._hdr[4]
            if props >= 9 * 5 * 5:
                raise CorruptArchive("ZIP-LZMA: bad properties byte")
            dict_size = int.from_bytes(self._hdr[5:9], "little")
            filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size,
                     "lc": props % 9, "lp": (props // 9) % 5, "pb": (props // 9) // 5}]
            self._dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
            data = bytes(self._hdr[9:])
            self._hdr = bytearray()
        if self._dec.eof:
            return b""             # хвост за маркером конца ZIP-члена не нужен
        return self._dec.decompress(data, self._output_size())

    def _pending(self, last_len):
        if self._dec is None or self._dec.eof:
            return False
        return not self._dec.needs_input


_FILTER_BY_NAME = {
    "gzip": GzipInflate, "gz": GzipInflate,
    "deflate": DeflateInflate,
    "bzip2": Bzip2Inflate, "bz2": Bzip2Inflate,
    "xz": XzInflate, "lzma": XzInflate,
}


def make_inflate(kind, creature=None, ratio_r0=_RATIO_R0):
    """Фильтр инфляции по имени кодека."""
    cls = _FILTER_BY_NAME.get(kind)
    if cls is None:
        raise UnsupportedFeature("decompression codec {0!r} is not supported".format(kind))
    return cls(creature, ratio_r0=ratio_r0)
