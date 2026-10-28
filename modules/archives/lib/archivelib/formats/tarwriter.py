# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.tarwriter — запись tar (ustar, при нужде PAX) и одиночных
сжатых файлов gz / bz2 / xz.

tar по POSIX (ustar): на каждого члена заголовок в 512 байт, затем данные,
дополненные нулями до 512. Числа — восьмеричные ASCII с нулём на конце, сумма
заголовка считается с полем суммы, заполненным пробелами. Имя длиннее 100 байт
делится по «/» на префикс (до 155) и имя (до 100); не делится — пишется
расширенный заголовок PAX с записью path. PAX нужен и для размера от 8 ГиБ и
для времени вне восьмеричного диапазона. Конец архива — два нулевых блока,
весь архив дополняется до записи в 10240 байт, как у распространённых tar.

Заголовок tar стоит до данных, поэтому add_stream требует точный размер:
куски, принёсшие больше или меньше заявленного, — ArchiveError, а не тихо
битый архив.

Внешнее сжатие (tar.gz, tar.bz2, tar.xz) — поток кодека поверх выхода, архив
целиком в памяти не держится.

Одиночный сжатый файл хранит ровно одного члена: gzip записывает в заголовок
его имя (последний компонент пути, UTF-8) и время; bzip2 и xz имён не хранят.
"""

from ..exceptions import ArchiveError
from .writer_base import WriterBase, _RawSink, _CompressSink, as_bytes

_TW_BLOCK = 512
_TW_RECORD = 10240
_TW_OCTAL_MAX = 0o77777777777          # предел 11 восьмеричных цифр (8 ГиБ − 1)
_TW_REG = b"0"
_TW_DIR = b"5"
_TW_PAX = b"x"


def _tw_octal(value, width):
    """Восьмеричное число в поле ширины width: цифры, ведущие нули, NUL."""
    return ("%0*o" % (width - 1, value)).encode("ascii") + b"\x00"


def _tw_split_name(name_b):
    """Разложить имя на (prefix, name) по ustar или вернуть None."""
    if len(name_b) <= 100:
        return b"", name_b
    # ищем самый правый «/», после которого имя влезает в 100, а префикс — в 155
    idx = name_b.rfind(b"/", 0, 156)
    while idx > 0:
        if len(name_b) - idx - 1 <= 100:
            return name_b[:idx], name_b[idx + 1:]
        idx = name_b.rfind(b"/", 0, idx)
    return None


def _tw_pax_record(key, value):
    """Запись PAX «длина ключ=значение\\n»; длина включает саму себя."""
    body = " {0}={1}\n".format(key, value).encode("utf-8")
    n = len(body)
    digits = len(str(n))
    while len(str(n + digits)) != digits:
        digits += 1
    return str(n + digits).encode("ascii") + body


def _tw_header(name_b, prefix_b, size, mtime, mode, typeflag):
    h = bytearray(_TW_BLOCK)
    h[0:len(name_b)] = name_b
    h[100:108] = _tw_octal(mode, 8)
    h[108:116] = _tw_octal(0, 8)
    h[116:124] = _tw_octal(0, 8)
    h[124:136] = _tw_octal(size, 12)
    h[136:148] = _tw_octal(mtime, 12)
    h[148:156] = b" " * 8
    h[156:157] = typeflag
    h[257:263] = b"ustar\x00"
    h[263:265] = b"00"
    h[345:345 + len(prefix_b)] = prefix_b
    chk = sum(h)
    h[148:156] = ("%06o" % chk).encode("ascii") + b"\x00 "
    return bytes(h)


class TarWriter(WriterBase):
    """Сессия записи tar. codec — None (голый tar) или "gzip" / "bzip2" / "xz"."""

    def __init__(self, dest, creature, policy=None, codec=None, level=6):
        super().__init__(dest, creature, policy)
        self._sink = _CompressSink(self._fp, codec, level) if codec else _RawSink(self._fp)
        self._broken = False

    # ---- публичный интерфейс ----
    def add_file(self, name, data, mtime=None, mode=0o644):
        """Добавить член name с содержимым data (bytes). mtime — секунды unix."""
        self._ensure_open()
        data = as_bytes(data)
        safe = self._safe_name(name)
        self._claim(safe)
        self._creature.stress(1, "tar-add-file")
        held = self._charge_chunk(len(data), "tar-add-bytes")
        try:
            self._write_header(safe, len(data), mtime, mode, _TW_REG)
            self._sink.write(data)
            self._pad(len(data))
        finally:
            self._creature.release(held)

    def add_stream(self, name, chunks, size=None, mtime=None, mode=0o644):
        """Добавить член name из итератора кусков bytes. size обязателен: tar
        пишет размер в заголовок до данных. Несовпадение — ArchiveError, после
        которого писатель считается испорченным."""
        self._ensure_open()
        if size is None or size < 0:
            raise ArchiveError("tar: add_stream needs the exact member size")
        safe = self._safe_name(name)
        self._claim(safe)
        self._creature.stress(1, "tar-add-stream")
        self._write_header(safe, size, mtime, mode, _TW_REG)
        done = 0
        for chunk in self._chunks(chunks, "tar-stream-chunk"):
            if done + len(chunk) > size:
                self._broken = True
                raise ArchiveError(
                    "tar: member {0!r} is longer than the declared size {1}".format(safe, size))
            self._sink.write(chunk)
            done += len(chunk)
        if done != size:
            self._broken = True
            raise ArchiveError(
                "tar: member {0!r} has {1} bytes, declared {2}".format(safe, done, size))
        self._pad(size)

    def add_dir(self, name, mtime=None, mode=0o755):
        """Добавить каталог."""
        self._ensure_open()
        safe = self._safe_name(name.rstrip("/")) + "/"
        if safe in self._names:
            return
        self._names.add(safe)
        self._creature.stress(1, "tar-add-dir")
        self._write_header(safe, 0, mtime, mode, _TW_DIR)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._creature.stress(1, "tar-close")
        end = b"\x00" * (2 * _TW_BLOCK)
        total = self._sink.written + len(end)
        end += b"\x00" * ((-total) % _TW_RECORD)
        self._sink.write(end)
        self._sink.finish()
        self._finish_output()

    # ---- внутреннее ----
    def _ensure_open(self):
        super()._ensure_open()
        if self._broken:
            raise ArchiveError("tar writer is broken by a previous size mismatch")

    def _pad(self, size):
        rem = size % _TW_BLOCK
        if rem:
            self._sink.write(b"\x00" * (_TW_BLOCK - rem))

    def _write_header(self, name, size, mtime, mode, typeflag):
        mtime = 0 if mtime is None else int(mtime)
        name_b = name.encode("utf-8")
        split = _tw_split_name(name_b)
        pax = []
        if split is None:
            pax.append(("path", name))
            # в ustar-поле — усечённое имя: старые читатели увидят хоть что-то
            split = (b"", name_b[-100:].lstrip(b"/") or b"_")
        if size > _TW_OCTAL_MAX:
            pax.append(("size", str(size)))
        if not 0 <= mtime <= _TW_OCTAL_MAX:
            pax.append(("mtime", str(mtime)))
        if pax:
            records = b"".join(_tw_pax_record(k, v) for k, v in pax)
            self._creature.stress(1, "tar-pax")
            base = name_b.rsplit(b"/", 1)[-1][:80] or b"_"
            self._sink.write(_tw_header(b"PaxHeaders/" + base, b"", len(records), 0, 0o644, _TW_PAX))
            self._sink.write(records)
            self._pad(len(records))
        hdr_size = size if size <= _TW_OCTAL_MAX else 0
        hdr_mtime = mtime if 0 <= mtime <= _TW_OCTAL_MAX else 0
        self._sink.write(_tw_header(split[1], split[0], hdr_size, hdr_mtime, mode & 0o7777, typeflag))


class SingleFileWriter(WriterBase):
    """Одиночный сжатый файл (gz / bz2 / xz): ровно один член."""

    def __init__(self, dest, creature, policy=None, codec="gzip", level=6):
        super().__init__(dest, creature, policy)
        self._codec = codec
        self._level = level
        self._sink = None

    def _open_sink(self, safe, mtime):
        if self._sink is not None:
            raise ArchiveError("a single compressed file holds exactly one member")
        gname = None
        if self._codec == "gzip" and safe:
            gname = safe.rsplit("/", 1)[-1].encode("utf-8")
        self._sink = _CompressSink(self._fp, self._codec, self._level,
                                   gzip_name=gname, gzip_mtime=0 if mtime is None else int(mtime))

    def add_file(self, name, data, mtime=None):
        """Записать единственного члена из bytes."""
        self._ensure_open()
        data = as_bytes(data)
        safe = self._safe_name(name)
        self._creature.stress(1, "single-add-file")
        self._open_sink(safe, mtime)
        held = self._charge_chunk(len(data), "single-add-bytes")
        try:
            self._sink.write(data)
        finally:
            self._creature.release(held)

    def add_stream(self, name, chunks, size=None, mtime=None):
        """Записать единственного члена из итератора кусков bytes; size не нужен."""
        self._ensure_open()
        safe = self._safe_name(name)
        self._creature.stress(1, "single-add-stream")
        self._open_sink(safe, mtime)
        for chunk in self._chunks(chunks, "single-stream-chunk"):
            self._sink.write(chunk)

    def add_dir(self, name, mtime=None):
        raise ArchiveError("a single compressed file cannot hold a directory")

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._creature.stress(1, "single-close")
        if self._sink is None:
            self._sink = _CompressSink(self._fp, self._codec, self._level)
        self._sink.finish()
        self._finish_output()
