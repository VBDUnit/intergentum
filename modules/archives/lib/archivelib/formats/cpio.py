# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.cpio — чтение cpio (newc, newc с CRC, odc).

cpio — последовательные записи [заголовок фиксированной ширины][имя][данные] с
выравниванием. Варианты: newc (поля ASCII-hex, "070701"), newc с CRC ("070702"),
odc (поля ASCII-octal, "070707"). Конец — запись с именем "TRAILER!!!".

Защита — как в tar: разбор заголовка (единица плюс упорство), выдача данных —
по объёму выданного.
"""

from .base import Archive, MemberStream, Entry
from ..safety import MemberKind
from ..exceptions import CorruptArchive, MemberNotFound
from ..veg import KIB_SHIFT

_MAGIC_NEWC = b"070701"
_MAGIC_NEWC_CRC = b"070702"
_MAGIC_ODC = b"070707"
_TRAILER = "TRAILER!!!"


def _align(n, to):
    return (n + to - 1) // to * to


class _CpioMemberStream(MemberStream):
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
        self._creature.stress(1, "cpio-read-chunk")
        self._creature.stress(want >> KIB_SHIFT, "cpio-read-bytes")
        self._stream.seek(self._offset + self._pos)
        data = self._stream.read(want)
        if len(data) < want:
            raise CorruptArchive("cpio: member {0!r} is truncated".format(self._entry.name))
        self._pos += len(data)
        return data


class CpioArchive(Archive):

    _FORMAT = "cpio"

    def _scan_entries(self):
        stream = self._stream
        stream.seek(0)
        magic = stream.read(6)
        stream.seek(0)
        if magic in (_MAGIC_NEWC, _MAGIC_NEWC_CRC):
            return self._scan_newc(stream)
        if magic == _MAGIC_ODC:
            return self._scan_odc(stream)
        raise CorruptArchive("cpio: unknown signature {0!r}".format(magic))

    # ---- newc (ASCII hex, 110-байтный заголовок) ----
    def _scan_newc(self, stream):
        entries = []
        pos = 0
        while True:
            stream.seek(pos)
            header = stream.read(110)
            if len(header) < 110:
                raise CorruptArchive("cpio (newc): truncated header")
            self._creature.stress(1, "cpio-header")
            if header[:6] not in (_MAGIC_NEWC, _MAGIC_NEWC_CRC):
                raise CorruptArchive("cpio (newc): bad record signature")

            def field(i):
                raw = header[6 + i * 8:6 + (i + 1) * 8]
                self._creature.stress_field(len(raw), "cpio-hexfield")
                try:
                    return int(raw, 16)
                except ValueError:
                    raise CorruptArchive("cpio (newc): non-numeric header field")

            namesize = field(11)
            filesize = field(6)
            mode = field(1)

            name_off = pos + 110
            self._creature.stress(1 + (namesize >> 4), "cpio-name")   # ДО чтения
            stream.seek(name_off)
            raw_name = stream.read(namesize)
            name = raw_name.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")

            # данные начинаются после имени, выровненного вместе с заголовком до 4
            data_off = _align(name_off + namesize, 4)
            if name == _TRAILER:
                break

            is_dir = (mode & 0o170000) == 0o040000
            kind = MemberKind.DIR if is_dir else self._kind_from_mode(mode)
            entries.append((
                Entry(name=name, size_hint=filesize, is_dir=is_dir, kind=kind,
                      packed_size=self._member_packed(0 if is_dir else filesize),
                      method=None if is_dir else self._member_method()),
                data_off, filesize,
            ))
            pos = _align(data_off + filesize, 4)

        self._offsets = {e.name: (off, sz) for (e, off, sz) in entries}
        return [e for (e, off, sz) in entries]

    # ---- odc (ASCII octal, 76-байтный заголовок) ----
    def _scan_odc(self, stream):
        entries = []
        pos = 0
        while True:
            stream.seek(pos)
            header = stream.read(76)
            if len(header) < 76:
                raise CorruptArchive("cpio (odc): truncated header")
            self._creature.stress(1, "cpio-header")
            if header[:6] != _MAGIC_ODC:
                raise CorruptArchive("cpio (odc): bad record signature")

            def ofield(off, width):
                raw = header[off:off + width]
                self._creature.stress_field(width, "cpio-octfield")
                try:
                    return int(raw, 8)
                except ValueError:
                    raise CorruptArchive("cpio (odc): non-numeric header field")

            namesize = ofield(59, 6)
            filesize = ofield(65, 11)
            mode = ofield(18, 6)

            name_off = pos + 76
            self._creature.stress(1 + (namesize >> 4), "cpio-name")   # ДО чтения
            stream.seek(name_off)
            raw_name = stream.read(namesize)
            name = raw_name.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")

            data_off = name_off + namesize
            if name == _TRAILER:
                break
            is_dir = (mode & 0o170000) == 0o040000
            kind = MemberKind.DIR if is_dir else self._kind_from_mode(mode)
            entries.append((
                Entry(name=name, size_hint=filesize, is_dir=is_dir, kind=kind,
                      packed_size=self._member_packed(0 if is_dir else filesize),
                      method=None if is_dir else self._member_method()),
                data_off, filesize,
            ))
            pos = data_off + filesize

        self._offsets = {e.name: (off, sz) for (e, off, sz) in entries}
        return [e for (e, off, sz) in entries]

    @staticmethod
    def _kind_from_mode(mode):
        t = mode & 0o170000
        if t == 0o120000:
            return MemberKind.SYMLINK
        if t == 0o010000:
            return MemberKind.FIFO
        if t in (0o020000, 0o060000):
            return MemberKind.DEVICE
        if t == 0o140000:
            return MemberKind.SOCKET
        return MemberKind.FILE

    def open_member(self, name):
        self._get_entries()
        if name not in self._offsets:
            raise MemberNotFound(name)
        entry = self._find_entry(name)
        if entry.is_dir:
            raise CorruptArchive("cannot open a directory as a stream: {0!r}".format(name))
        self._creature.stress(1, "cpio-open-member")
        off, sz = self._offsets[name]
        return _CpioMemberStream(entry, self._creature, self._stream, off, sz)
