# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.ar — чтение Unix ar (.a, .deb, .lib).

Сигнатура "!<arch>\\n", затем записи [60-байтный ASCII-заголовок][данные,
выровненные до 2]. Длинные имена — два диалекта:
  * GNU: имена длиннее 15 символов лежат в служебном члене "//", в заголовке —
    "/<смещение>";
  * BSD: "#1/<длина>", настоящее имя — первые <длина> байт данных.

Защита — как в tar: разбор заголовка (единица плюс упорство), выдача данных —
по объёму выданного.
"""

from .base import Archive, MemberStream, Entry
from ..safety import MemberKind
from ..exceptions import CorruptArchive, MemberNotFound

_AR_SIG = b"!<arch>\n"
_HDR = 60


class _ArMemberStream(MemberStream):
    def __init__(self, entry, creature, stream, data_offset, data_size):
        super().__init__(entry, creature)
        self._stream = stream
        self._pos = 0
        self._offset = data_offset
        self._size = data_size

    def _read_chunk(self, size):
        remaining = self._size - self._pos
        if remaining <= 0:
            return b""
        want = min(size, remaining)
        self._creature.stress(1, "ar-read-chunk")
        self._creature.stress(want, "ar-read-bytes")     # объём → серотонин
        self._stream.seek(self._offset + self._pos)
        data = self._stream.read(want)
        if len(data) < want:
            raise CorruptArchive("ar: member {0!r} is truncated".format(self._entry.name))
        self._pos += len(data)
        return data


class ArArchive(Archive):

    _FORMAT = "ar"

    def _scan_entries(self):
        stream = self._stream
        stream.seek(0)
        if stream.read(len(_AR_SIG)) != _AR_SIG:
            raise CorruptArchive("ar: missing !<arch> signature")

        entries = []
        gnu_names = b""            # содержимое члена "//" (таблица длинных имён GNU)
        pos = len(_AR_SIG)
        while True:
            stream.seek(pos)
            header = stream.read(_HDR)
            if len(header) < _HDR:
                break              # конец
            self._creature.stress(1, "ar-header")
            if header[58:60] != b"\x60\x0a":
                raise CorruptArchive("ar: bad header terminator")

            raw_name = header[0:16]
            self._creature.stress(1, "ar-name")
            size_field = header[48:58]
            self._creature.stress_field(10, "ar-size")
            try:
                size = int(size_field.decode("ascii").strip() or "0")
            except ValueError:
                raise CorruptArchive("ar: non-numeric member size")

            data_off = pos + _HDR
            name = raw_name.decode("ascii", "surrogateescape").rstrip()

            # служебные члены GNU: "/" (symbol table), "//" (long name table)
            if name in ("/", "/SYM64/"):
                pos = data_off + _align2(size)
                continue
            if name == "//":
                self._creature.stress_field(size, "ar-gnu-table")   # ДО чтения
                self._creature.charge(size, "ar-gnu-table-buf")
                stream.seek(data_off)
                gnu_names = stream.read(size)
                self._creature.release(size)
                pos = data_off + _align2(size)
                continue

            actual_name, extra = self._resolve_name(name, gnu_names, stream, data_off)
            member_off = data_off + extra
            member_size = size - extra
            entries.append((
                Entry(name=actual_name, size_hint=member_size, is_dir=False,
                      kind=MemberKind.FILE,
                      packed_size=self._member_packed(member_size),
                      method=self._member_method()),
                member_off, member_size,
            ))
            pos = data_off + _align2(size)

        self._offsets = {e.name: (off, sz) for (e, off, sz) in entries}
        return [e for (e, off, sz) in entries]

    def _resolve_name(self, name, gnu_names, stream, data_off):
        """Вернуть (реальное_имя, сколько_байт_данных_ушло_на_имя)."""
        # BSD длинное имя: "#1/<len>"
        if name.startswith("#1/"):
            try:
                ln = int(name[3:])
            except ValueError:
                raise CorruptArchive("ar (BSD): bad name length")
            self._creature.stress(1 + (ln >> 4), "ar-bsd-name")   # ДО чтения
            stream.seek(data_off)
            raw = stream.read(ln)
            return raw.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape"), ln
        # GNU длинное имя: "/<offset>" в таблице "//"
        if name.startswith("/") and name[1:].isdigit():
            off = int(name[1:])
            end = gnu_names.find(b"\n", off)
            chunk = gnu_names[off:end if end >= 0 else None]
            nm = chunk.rstrip(b"/").decode("utf-8", "surrogateescape")
            return nm, 0
        # обычное имя GNU оканчивается '/'
        return name.rstrip("/"), 0

    def open_member(self, name):
        self._get_entries()
        if name not in self._offsets:
            raise MemberNotFound(name)
        entry = self._find_entry(name)
        self._creature.stress(1, "ar-open-member")
        off, sz = self._offsets[name]
        return _ArMemberStream(entry, self._creature, self._stream, off, sz)


def _align2(n):
    return n + (n & 1)
