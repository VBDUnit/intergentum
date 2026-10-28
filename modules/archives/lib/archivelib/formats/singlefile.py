# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.singlefile — одиночный сжатый файл (`logs.gz`, `dump.sql.xz`).

`.tar.gz` — это tar ВНУТРИ gzip, а `logs.gz` — просто один файл под gzip, без
всякого контейнера. Второй случай в природе встречается не реже первого
(`*.jsonl.gz`, `dump.sql.gz`, ротация логов), поэтому он разбирается как архив
ровно из одного члена.

Имя члена: gzip хранит оригинальное имя в заголовке (флаг FNAME) — берём оттуда;
иначе имя исходного файла без последнего расширения; иначе "data".

Заряд организма живёт в фильтре инфляции и в DecompressedStream (окно — под
кортизолом); здесь — единица за кусок и единица за КиБ выдачи.
"""

from .base import Archive, MemberStream, Entry
from ..safety import MemberKind
from ..exceptions import MemberNotFound
from ..veg import KIB_SHIFT


_GZIP_FLAG_FNAME = 0x08

_STRIP_EXT = (".gz", ".bz2", ".xz", ".lzma", ".z", ".tgz", ".tbz2", ".txz")


def gzip_stored_name(head):
    """Достать оригинальное имя из gzip-заголовка (флаг FNAME), иначе None.

    Раскладка: \\x1f\\x8b, CM, FLG, MTIME(4), XFL, OS, [EXTRA], [NAME\\0], ...
    """
    if len(head) < 10 or head[0] != 0x1F or head[1] != 0x8B:
        return None
    flg = head[3]
    pos = 10
    if flg & 0x04:                       # FEXTRA
        if len(head) < pos + 2:
            return None
        xlen = head[pos] | (head[pos + 1] << 8)
        pos += 2 + xlen
    if not (flg & _GZIP_FLAG_FNAME):
        return None
    end = head.find(b"\x00", pos)
    if end < 0:
        return None
    raw = head[pos:end]
    try:
        # по спеке имя в latin-1, но на практике часто utf-8
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def gzip_stored_mtime(head):
    """Время модификации из gzip-заголовка (поле MTIME), 0 если не задано."""
    if len(head) < 10 or head[0] != 0x1F or head[1] != 0x8B:
        return 0
    return (head[4] | (head[5] << 8) | (head[6] << 16) | (head[7] << 24))


def guess_member_name(source_name, gzip_head=None):
    """Имя единственного члена: из gzip-заголовка, иначе из имени файла."""
    if gzip_head:
        stored = gzip_stored_name(gzip_head)
        if stored:
            return stored.rsplit("/", 1)[-1]
    if source_name:
        base = str(source_name).replace("\\", "/").rsplit("/", 1)[-1]
        low = base.lower()
        for ext in _STRIP_EXT:
            if low.endswith(ext):
                stripped = base[: -len(ext)]
                # .tgz → .tar (архив внутри всё-таки tar-подобный по имени)
                if ext in (".tgz", ".tbz2", ".txz"):
                    return stripped + ".tar"
                return stripped or "data"
    return "data"


class SingleFileArchive(Archive):
    """Архив ровно из одного члена: распакованный поток целиком.

    Размер заранее неизвестен (сжатый поток его не объявляет), поэтому size_hint
    равен 0 — это честнее, чем выдумать число: ничего не заявлено — ничего и не
    обещаем.
    """

    _FORMAT_OF = {"gzip": "gz", "bzip2": "bz2", "xz": "xz"}

    def __init__(self, stream, creature, member_name="data", content_policy=None,
                 stored_name=None, compression=None, mtime=0, packed_size=None):
        super().__init__(stream, creature)
        self._member_name = member_name
        self._cp = content_policy
        # ЯВНЫЙ доступ к тому, что реально лежало в заголовке:
        #   stored_name — имя из gzip FNAME, либо None (у bz2/xz его не бывает);
        #   member_name — то же имя, либо угаданное из пути, либо "data".
        # Различать важно: "имя пришло из архива" и "имя мы придумали" — разные
        # вещи для того, кто решает, куда класть файл.
        self.stored_name = stored_name
        self.compression = compression      # "gzip" | "bzip2" | "xz"
        self.mtime = mtime                  # из gzip MTIME, иначе 0
        self._packed = packed_size          # длина сжатого потока, если известна

    @property
    def format(self):
        return self._FORMAT_OF.get(self.compression, self.compression)

    @property
    def is_solid(self):
        return False

    def _entry(self):
        # CRC из хвоста gzip не отдаём: у склеенных потоков он относится только
        # к последнему, а не ко всему содержимому
        return Entry(name=self._member_name, size_hint=0, is_dir=False,
                     kind=MemberKind.FILE, mtime=self.mtime,
                     packed_size=self._packed, method=self.compression)

    def _scan_entries(self):
        self._creature.stress(1, "singlefile-scan")
        return [self._entry()]

    def open_member(self, name):
        if name != self._member_name:
            raise MemberNotFound(name)
        # Распакованный размер заранее неизвестен (поток сжат): член выдаётся
        # лениво из распакованного потока. Память и работу заряжают фильтр
        # инфляции и окно потока; склейка целиком (read) платит кортизолом сама.
        self._creature.stress(1, "singlefile-open")
        self._stream.seek(0)
        return _SingleFileStream(self._entry(), self._creature, self._stream)


class _SingleFileStream(MemberStream):
    def __init__(self, entry, creature, stream):
        super().__init__(entry, creature)
        self._stream = stream
        self._pos = 0

    def _read_chunk(self, size):
        self._creature.stress(1, "singlefile-chunk")
        self._stream.seek(self._pos)
        data = self._stream.read(size)
        self._creature.stress(len(data) >> KIB_SHIFT, "singlefile-bytes")
        self._pos += len(data)
        return data
