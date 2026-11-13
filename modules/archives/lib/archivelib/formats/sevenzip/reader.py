# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.sevenzip.reader — чтение 7z.

Устройство: [сигнатурный заголовок 32 байта] [упакованные потоки] [next header].
Next header бывает:
  * обычным Header (0x01) — разбирается напрямую;
  * ENCODED_HEADER (0x17) — заголовок сам сжат (и может быть зашифрован): его
    распаковка идёт под тем же организмом, что и любая папка, и только потом
    разбирается.

Solid: папка распаковывается одним проходом и кэшируется, член — срез по
смещению. Первый доступ к папке оплачивает распаковку; другая папка — своя
распаковка.

Защита: поля заголовка — в ByteReader; глубина графа кодеров — в разборе
папки; объём выданных байт — здесь, при выдаче члена.
"""

import struct

from ..base import Archive, MemberStream, Entry
from ...safety import MemberKind
from ...safety.content_policy import ContentPolicy
from ...exceptions import CorruptArchive, MemberNotFound, BadPassword
from ...veg import KIB_SHIFT
from .primitives import ByteReader, PID
from .header import parse_header, _parse_streams_info
from .decoder import decode_folder, folder_method, folder_encrypted

_SEVENZIP_SIG = b"7z\xbc\xaf\x27\x1c"
_SIG_SIZE = 32


class _SevenZipMemberStream(MemberStream):
    """Выдаёт член из уже распакованной папки (срез по смещению). Заряжает
    объём выданных байт."""

    def __init__(self, entry, creature, folder_data, offset, size):
        super().__init__(entry, creature)
        self._data = folder_data
        self._offset = offset
        self._size = size
        self._pos = 0

    def _read_chunk(self, size):
        remaining = self._size - self._pos
        if remaining <= 0:
            return b""
        want = min(size, remaining)
        self._creature.stress(1, "7z-read-chunk")
        self._creature.stress(want >> KIB_SHIFT, "7z-read-bytes")
        start = self._offset + self._pos
        chunk = self._data[start:start + want]
        self._pos += len(chunk)
        return bytes(chunk)


class SevenZipArchive(Archive):

    _FORMAT = "7z"

    def __init__(self, stream, creature, content_policy=None, password=None):
        super().__init__(stream, creature, password=password)
        self._cp = content_policy or ContentPolicy(strict=True)
        self._streams = None            # StreamsInfo
        self._files = None              # [FileEntry]
        self._folder_cache = {}         # index folder → распакованные bytes (курсор)
        self._member_map = {}           # имя → (folder_idx, offset, size, crc)
        self._hdr_enc = None            # заголовок зашифрован (читается лениво)
        # пароль подтверждён: зашифрованный заголовок расшифровался, распаковался
        # и разобрался. У 7z-AES проверочного значения нет, иначе пароль
        # проверить нечем
        self._pw_confirmed = False

    @property
    def headers_encrypted(self):
        """Заголовок сжат и зашифрован (-mhe): видно по цепочке кодеров его
        folder, без расшифровки."""
        if self._hdr_enc is None:
            self._creature.stress(1, "7z-header-kind")
            nh = self._read_next_header()
            enc = False
            if nh and nh[0] == PID.ENCODED_HEADER:
                r = ByteReader(nh, self._creature)
                r.read_byte()
                si = _parse_streams_info(r, self._creature)
                enc = any(folder_encrypted(f) for f in si.folders)
            self._hdr_enc = enc
        return self._hdr_enc

    @property
    def is_solid(self):
        """Хотя бы один folder несёт больше одного члена. Без пароля при
        зашифрованном заголовке неизвестно — None."""
        if self.headers_encrypted and self._password is None:
            return None
        self._get_entries()
        if self._streams is None:
            return False
        return any(f.num_unpack_substreams > 1 for f in self._streams.folders)

    def _read_next_header(self):
        """Сырые байты next header (b"" у пустого архива)."""
        stream = self._stream
        stream.seek(0)
        sig = stream.read(_SIG_SIZE)
        if len(sig) < _SIG_SIZE or sig[:6] != _SEVENZIP_SIG:
            raise CorruptArchive("7z: missing 7z signature")
        (nh_offset, nh_size, nh_crc) = struct.unpack("<QQI", sig[12:32])
        if nh_size == 0:
            return b""
        self._creature.stress_field(nh_size, "7z-next-header")
        stream.seek(_SIG_SIZE + nh_offset)
        nh = stream.read(nh_size)
        if len(nh) < nh_size:
            raise CorruptArchive("7z: next header truncated")
        return nh

    def _scan_entries(self):
        # signature header: [6 magic][2 version][4 startHeaderCRC][20 startHeader]
        nh = self._read_next_header()
        if not nh:
            # пустой архив
            self._streams = None
            self._files = []
            return []

        # определить тип: encoded (сжатый) или plain
        r = ByteReader(nh, self._creature)
        first = r.read_byte()
        hdr_enc = False
        if first == PID.ENCODED_HEADER:
            # ХЕДЕР-БОМБА: заголовок сам сжат — распаковать со страхом
            nh, hdr_enc = self._decode_encoded_header(nh)
        # разобрать (уже plain) заголовок
        try:
            streams, files = parse_header(nh, self._creature)
        except CorruptArchive:
            if hdr_enc:
                raise BadPassword("7z: wrong password or damaged data (encrypted header)")
            raise
        if hdr_enc:
            self._pw_confirmed = True
        self._streams = streams
        self._files = files
        return self._build_entries()

    def _decode_encoded_header(self, nh):
        """Распаковать ENCODED_HEADER: это StreamsInfo, описывающий, как получить
        настоящий заголовок из упакованных данных — под тем же организмом."""
        r = ByteReader(nh, self._creature)
        pid = r.read_byte()             # ENCODED_HEADER (0x17)
        if pid != PID.ENCODED_HEADER:
            raise CorruptArchive("7z: ENCODED_HEADER expected")
        si = _parse_streams_info(r, self._creature)
        if not si.folders:
            raise CorruptArchive("7z: encoded header without folders")
        # распаковать единственный folder заголовка
        enc = folder_encrypted(si.folders[0])
        data = self._decode_guarded(si, 0, "encrypted header")
        return data, enc

    def _decode_guarded(self, streams, folder_idx, what):
        """Распаковать folder. Folder с AES при неподтверждённом пароле: сбой
        распаковки — неверный пароль либо порча, BadPassword; при
        подтверждённом — порча, CorruptArchive."""
        try:
            return self._decode_folder_data(streams, folder_idx)
        except CorruptArchive:
            if folder_encrypted(streams.folders[folder_idx]) and not self._pw_confirmed:
                raise BadPassword("7z: wrong password or damaged data ({0})".format(what))
            raise

    def _decode_folder_data(self, streams, folder_idx):
        """Прочитать упакованные потоки folder и распаковать его целиком."""
        folder = streams.folders[folder_idx]
        # смещения пакетов: pack_pos + сумма предыдущих pack_sizes
        base = _SIG_SIZE + streams.pack_pos
        # индекс первого пакета этого folder = сумма packed-потоков предыдущих
        pack_index = 0
        for i in range(folder_idx):
            pack_index += len(streams.folders[i].packed_indices)
        offset = base + sum(streams.pack_sizes[:pack_index])

        packed = []
        num_packed = len(folder.packed_indices) or 1
        for k in range(num_packed):
            if pack_index + k >= len(streams.pack_sizes):
                raise CorruptArchive("7z: folder refers to a missing packed stream")
            size = streams.pack_sizes[pack_index + k]
            self._stream.seek(offset)
            chunk = self._stream.read(size)
            if len(chunk) < size:
                raise CorruptArchive("7z: packed stream truncated")
            packed.append(chunk)
            offset += size

        return decode_folder(folder, packed, self._creature, self._password)

    def _build_entries(self):
        entries = []
        files = self._files
        streams = self._streams

        # сведения о folder'ах: метод, шифрование, упакованный размер
        finfo = []
        if streams is not None:
            pack_index = 0
            for folder in streams.folders:
                method, enc = folder_method(folder)
                n = len(folder.packed_indices) or 1
                packed = sum(streams.pack_sizes[pack_index:pack_index + n])
                pack_index += n
                finfo.append((method, enc, packed))

        # сопоставить файлы-с-потоком folder'ам и подпотокам
        folder_idx = 0
        sub_idx = 0
        sub_offset = 0
        for f in files:
            if not f.has_stream:
                kind = MemberKind.DIR if f.is_dir else MemberKind.FILE
                entries.append(Entry(name=f.name, size_hint=0,
                                     is_dir=f.is_dir, kind=kind, mtime=f.mtime or 0,
                                     packed_size=0,
                                     method=None if f.is_dir else "store"))
                continue
            if streams is None or folder_idx >= len(streams.folders):
                raise CorruptArchive("7z: file refers to a nonexistent folder")
            folder = streams.folders[folder_idx]
            size = folder.substream_sizes[sub_idx]
            crc = (folder.substream_crcs[sub_idx]
                   if sub_idx < len(folder.substream_crcs) else None)
            if crc is None and folder.num_unpack_substreams == 1:
                crc = folder.crc
            self._member_map[f.name] = (folder_idx, sub_offset, size, crc)
            method, enc, packed = finfo[folder_idx]
            entries.append(Entry(
                name=f.name, size_hint=size, is_dir=False, kind=MemberKind.FILE,
                mtime=f.mtime or 0,
                # член solid-folder: упакованный размер свой не известен
                packed_size=packed if folder.num_unpack_substreams == 1 else None,
                method=method, crc32=crc, encrypted=enc))
            sub_offset += size
            sub_idx += 1
            if sub_idx >= folder.num_unpack_substreams:
                folder_idx += 1
                sub_idx = 0
                sub_offset = 0
        return entries

    def open_member(self, name):
        self._get_entries()
        if name not in self._member_map:
            # каталог или пустой файл
            for e in self._entries:
                if e.name == name and (e.is_dir or e.size_hint == 0):
                    self._creature.stress(1, "7z-open-empty")
                    return _SevenZipMemberStream(e, self._creature, b"", 0, 0)
            raise MemberNotFound(name)

        folder_idx, offset, size, crc = self._member_map[name]
        self._creature.stress(1, "7z-open-member")

        # солид-курсор: folder распаковывается один раз и кэшируется.
        # первый доступ платит распаковкой; повторный — из кэша.
        if folder_idx not in self._folder_cache:
            data = self._decode_guarded(self._streams, folder_idx, repr(name))
            # распакованная папка оседает в кэше как живая память, пока открыт архив
            self._creature.charge(len(data), "7z-folder-cache")
            self._folder_cache[folder_idx] = data
        folder_data = self._folder_cache[folder_idx]

        entry = self._find_entry(name)
        # проверка CRC подпотока, если задан
        if crc is not None and self._cp.verify_crc:
            try:
                self._cp.verify_crc32(folder_data[offset:offset + size], crc, name)
            except CorruptArchive:
                if (folder_encrypted(self._streams.folders[folder_idx])
                        and not self._pw_confirmed):
                    raise BadPassword("7z: wrong password or damaged data ({0!r})".format(name))
                raise
        return _SevenZipMemberStream(entry, self._creature, folder_data,
                                     offset, size)
