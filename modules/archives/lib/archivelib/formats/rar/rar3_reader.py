# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_reader — ридер RAR3 (read-only).

Контейнер, листинг и извлечение RAR 2.9–4.x. Метод store (0x30) — прямая копия;
сжатые методы (0x31–0x35) распаковывает rar3_decoder. Многотомные архивы (тома
передаются списком), solid-группы, шифрование -p и -hp.
"""

from .rar3_blocks import (
    BLOCK_ARCHIVE, Rar3Block,
    read_block_header, RAR3_SIGNATURE,
    BLOCK_FILE, BLOCK_END, BLOCK_SUB, BLOCK_NEWSUB, M_STORE,
)
import zlib
from .rar3_file import parse_file_header
from .rar3_decoder import rar3_decompress, rar3_decompress_solid
from .rar3_crypto import derive_key_iv, decrypt_cbc, aligned16
import struct
from ..base import Archive, MemberStream, Entry
from ...safety import MemberKind
from ...exceptions import CorruptArchive, UnsupportedFeature, PasswordRequired, BadPassword, MemberNotFound
from ...veg import KIB_SHIFT

# версии алгоритма, которые распаковывает rar3_decoder (29 — RAR 2.9..4.x; 36 —
# та же схема в заголовках RAR 3.6+)
_SUPPORTED_UNP_VER = (29, 36)
from ...safety.content_policy import ContentPolicy, Crc32Checker


class Rar3Archive(Archive):
    """Ридер RAR 2.9/3.x."""

    _FORMAT = "rar3"

    def __init__(self, stream, creature, content_policy=None, password=None,
                 volumes=None):
        super().__init__(stream, creature, password=password)
        self._cp = content_policy or ContentPolicy(strict=True)
        self._by_name = {}
        self._file_order = []       # fe в порядке архива (для solid-групп)
        self._solid_cache = {}      # id группы → распакованный буфер группы
        # многотомность: список потоков-томов (первый = self._stream)
        self._volumes = [stream] + (volumes or [])
        self._arc_flags = None      # флаги блока архива (читаются лениво)
        self._hp = False            # заголовки зашифрованы (-hp)
        # пароль подтверждён: заголовки -hp расшифровались и сошлись по CRC
        self._pw_confirmed = False
        self._order_map = None      # id члена → номер в порядке архива
        self._keys = {}             # соль → (ключ, вектор)

    def _archive_flags(self):
        """Флаги блока архива: он не шифруется даже при -hp, читается без пароля."""
        if self._arc_flags is None:
            self._creature.stress(1, "rar3-archive-flags")
            self._stream.seek(0)
            if self._stream.read(7) != RAR3_SIGNATURE:
                raise CorruptArchive("RAR3: bad signature")
            arc = read_block_header(self._stream, 7, self._creature)
            self._arc_flags = arc.flags if arc is not None and arc.type == BLOCK_ARCHIVE else 0
        return self._arc_flags

    @property
    def is_solid(self):
        return bool(self._archive_flags() & _MHD_SOLID)

    @property
    def headers_encrypted(self):
        return bool(self._archive_flags() & _MHD_PASSWORD)

    def _scan_entries(self):
        self._stream.seek(0)
        sig = self._stream.read(7)
        if sig != RAR3_SIGNATURE:
            raise CorruptArchive("RAR3: bad signature")

        # ARCHIVE-блок (0x73): проверим флаг шифрования заголовков (0x0080)
        arc = read_block_header(self._stream, 7, self._creature)
        if arc is not None and arc.type == BLOCK_ARCHIVE and (arc.flags & _MHD_PASSWORD):
            self._hp = True
            return self._scan_encrypted_headers3(arc)

        # многотомный скан: обойти все тома по порядку, склеить split-файлы.
        # Entry строится после скана: у многотомного члена упакованный размер и
        # CRC становятся итоговыми только на последнем томе.
        members = []
        pending_split = None    # fe, ожидающий продолжения в следующем томе
        for vol_idx, vol in enumerate(self._volumes):
            vol.seek(0)
            vsig = vol.read(7)
            if vsig != RAR3_SIGNATURE:
                raise CorruptArchive(
                    "RAR3: bad signature of volume {0}".format(vol_idx))
            offset = 7
            while True:
                block = read_block_header(vol, offset, self._creature)
                if block is None or block.type == BLOCK_END:
                    break
                if block.type == BLOCK_FILE:
                    fe = parse_file_header(block, self._creature)
                    seg = (vol, fe.data_offset, fe.pack_size)
                    if fe.split_before and pending_split is not None:
                        # продолжение файла из предыдущего тома — добавить сегмент.
                        # CRC файла хранится в ПОСЛЕДНЕМ куске (где split_after=false)
                        pending_split.segments.append(seg)
                        pending_split.pack_size += fe.pack_size
                        pending_split.crc = fe.crc
                    else:
                        # новый файл
                        fe.segments = [seg]
                        self._by_name[fe.name] = fe
                        self._file_order.append(fe)
                        members.append(fe)
                        pending_split = fe
                    if not fe.split_after:
                        pending_split = None
                elif block.type in (BLOCK_SUB, BLOCK_NEWSUB):
                    pass
                next_off = block.data_offset + (block.data_size or 0)
                if next_off <= offset:
                    raise CorruptArchive("RAR3: block chain does not advance")
                offset = next_off

        return [_entry_of3(fe) for fe in members]

    def _scan_encrypted_headers3(self, arc):
        """RAR3 -hp: после блока архива каждый заголовок идёт так: соль (8 байт),
        затем заголовок, зашифрованный AES-128-CBC ключом и вектором из пароля и
        этой соли, выровненный до 16. Данные файла лежат открыто по смещению
        после заголовка, зашифрованные ключом из соли файла (или из соли
        заголовка, если своей у файла нет); их длина — упакованный размер."""
        if self._password is None:
            raise PasswordRequired("RAR3: archive headers are encrypted")
        stream = self._stream
        stream.seek(0, 2)
        end = stream.tell()
        entries = []
        pos = arc.data_offset            # сразу после блока архива
        while pos + 8 + 16 <= end:
            self._creature.stress(1, "rar3-hp-header")
            stream.seek(pos)
            salt = stream.read(8)
            key, iv = self._key_for_salt(salt)
            first = stream.read(16)
            dec = decrypt_cbc(key, iv, first, self._creature)
            crc, btype, flags, hsize = _unpack_block_head(dec)
            if hsize < 7:
                raise self._hp_header_failure(entries)
            enc_len = aligned16(hsize)
            if enc_len > 16:
                self._creature.stress_field(hsize, "rar3-hp-header")
                stream.seek(pos + 8)
                body = stream.read(enc_len)
                if len(body) < enc_len:
                    raise self._hp_header_failure(entries)
                dec = decrypt_cbc(key, iv, body, self._creature)
            # CRC заголовка — младшие 16 бит CRC32 от байта 2 до конца
            # заголовка: несошедшийся первый заголовок — неверный пароль
            if zlib.crc32(dec[2:hsize]) & 0xFFFF != crc:
                raise self._hp_header_failure(entries)
            self._pw_confirmed = True
            if btype == BLOCK_END:
                break
            add_size = _u32(dec, 7) if flags & 0x8000 else 0
            data_off = pos + 8 + enc_len
            if btype == BLOCK_FILE:
                blk = _make_block(dec[:hsize], add_size, data_off)
                fe = parse_file_header(blk, self._creature)
                fe._enc_data_off = salt          # соль заголовка: запасной ключ данных
                self._by_name[fe.name] = fe
                self._file_order.append(fe)
                entries.append(_entry_of3(fe, hp=True))
            nxt = data_off + add_size
            if nxt <= pos:
                raise CorruptArchive("RAR3: block chain does not advance")
            pos = nxt
        if not self._pw_confirmed:
            raise BadPassword("RAR3: wrong password (headers could not be decrypted)")
        return entries

    def _key_for_salt(self, salt):
        """Ключ и вектор из пароля и соли; вывод дорогой (2^18 раундов SHA-1),
        поэтому один раз на соль."""
        kv = self._keys.get(salt)
        if kv is None:
            kv = derive_key_iv(self._password, salt, self._creature)
            self._keys[salt] = kv
        return kv

    def _hp_header_failure(self, entries):
        """Заголовок -hp не сошёлся: на первом — неверный пароль, дальше —
        повреждённые данные (пароль уже подтверждён первым заголовком)."""
        if not self._pw_confirmed:
            return BadPassword("RAR3: wrong password (encrypted headers)")
        return CorruptArchive("RAR3: damaged encrypted header after {0} members".format(len(entries)))

    def _order_index(self, fe):
        """Номер члена в порядке архива (карта строится один раз)."""
        if self._order_map is None:
            self._creature.stress(1 + (len(self._file_order) >> 4), "rar3-order-map")
            self._order_map = {id(g): i for i, g in enumerate(self._file_order)}
        idx = self._order_map.get(id(fe))
        if idx is None:
            raise MemberNotFound(fe.name)
        return idx

    def _starts_solid_group(self, fe):
        """Первый член solid-группы флага solid не несёт: группу выдаёт
        следующий член с флагом."""
        nxt = self._order_index(fe) + 1
        return nxt < len(self._file_order) and self._file_order[nxt].solid

    def _decrypt_member(self, fe, name):
        """Расшифровать данные члена ключом из пароля и соли файла (при -hp без
        своей соли — из соли его заголовка). Данные читаются по смещению."""
        if self._password is None:
            raise PasswordRequired("RAR3: member {0!r} is encrypted".format(name))
        salt = fe.salt if fe.salt is not None else fe._enc_data_off
        if salt is None:
            raise CorruptArchive("RAR3: no salt for encrypted member {0!r}".format(name))
        key, iv = self._key_for_salt(salt)
        enc = self._read_pack(fe)
        return decrypt_cbc(key, iv, enc[:len(enc) & ~15], self._creature)

    def _unpack_failure(self, name, cause=None):
        """Сбой распаковки или суммы зашифрованного члена. Пароль подтверждён
        заголовками -hp — значит повреждены данные; иначе (у RAR3 -p нет
        проверочного значения) правда может быть неверный пароль."""
        if self._pw_confirmed:
            detail = " ({0})".format(cause) if cause is not None else ""
            return CorruptArchive(
                "RAR3: damaged data in {0!r}; the password is correct{1}".format(name, detail))
        return BadPassword("RAR3: wrong password or damaged data ({0!r})".format(name))



    def open_member(self, name):
        self._get_entries()
        fe = self._by_name.get(name)
        if fe is None:
            raise MemberNotFound(name)
        if fe.is_dir:
            raise CorruptArchive("RAR3: {0!r} is a directory".format(name))
        if fe.method != M_STORE and fe.unp_ver not in _SUPPORTED_UNP_VER:
            raise UnsupportedFeature(
                "RAR3: compression version {0} is not supported".format(fe.unp_ver))
        if fe.method != M_STORE and (fe.solid or self._starts_solid_group(fe)):
            # член solid-группы (зашифрованный или нет): группа распаковывается
            # общим потоком один раз и кэшируется
            limited = getattr(self._creature, "decline_unbounded_solid", None)
            if limited is not None:
                limited()
            out = self._extract_solid(fe, name)
            return _Rar3MemStream(_entry_of3(fe, self._hp), self._creature, out)

        if fe.encrypted:
            packed = self._decrypt_member(fe, name)
            try:
                if fe.method == M_STORE:
                    out = packed[:fe.unp_size]
                else:
                    out = rar3_decompress(packed, fe.unp_size, self._creature)
            except CorruptArchive as e:
                raise self._unpack_failure(name, e)
            if len(out) != fe.unp_size:
                raise self._unpack_failure(name)
            if fe.crc is not None and (zlib.crc32(out) & 0xFFFFFFFF) != fe.crc \
                    and self._cp.verify_crc:
                raise self._unpack_failure(name, "CRC mismatch")
            return _Rar3MemStream(_entry_of3(fe, self._hp), self._creature, out)

        if fe.method == M_STORE:
            self._creature.stress(1, "rar3-open-store")
            crc = Crc32Checker(fe.crc, name, self._cp)
            return _Rar3StoreStream(
                _entry_of3(fe, self._hp), self._creature, self._stream,
                fe.data_offset, fe.pack_size, crc)

        # методы 0x31-0x35: Unpack29 (LZ; PPMd-блоки → отдельный слой)
        self._creature.stress(1 + (fe.pack_size >> 16), "rar3-read-pack")
        packed = self._read_pack(fe)
        reserve = getattr(self._creature, "reserve_block_output", None)
        if reserve is not None:
            reserve(fe.unp_size)
        out = rar3_decompress(packed, fe.unp_size, self._creature)
        if reserve is not None:
            self._creature.correct_block_output(fe.unp_size, len(out))
        if fe.crc is not None:
            if (zlib.crc32(out) & 0xFFFFFFFF) != fe.crc and self._cp.verify_crc:
                raise CorruptArchive("RAR3: CRC mismatch for {0!r}".format(name))
        return _Rar3MemStream(_entry_of3(fe, self._hp), self._creature, out)

    def _read_pack(self, fe):
        """Прочитать pack-данные файла, склеив сегменты из всех томов (multi-volume)."""
        # pack_size заявлен заголовком (вход врага). Кортизол ДО чтения —
        # иначе гигантский заявленный размер материализуется в память молча.
        segs = getattr(fe, "segments", None)
        total = fe.pack_size if not segs else sum(sz for (_v, _o, sz) in segs)
        self._creature.charge(total, "rar3-pack-read")
        try:
            if not segs:
                self._stream.seek(fe.data_offset)
                return self._stream.read(fe.pack_size)
            parts = []
            for vol, off, size in segs:
                vol.seek(off)
                parts.append(vol.read(size))
            return b"".join(parts)
        finally:
            self._creature.release(total)

    def _extract_solid(self, fe, name):
        """Извлечь файл из solid-группы.

        Группа (от члена без флага solid до последнего члена с ним) распаковывается
        при первом обращении целиком, одним непрерывным потоком, и кэшируется —
        иначе чтение файлов по порядку распаковывало бы группу заново для каждого.
        В LZ-поток идут только сжатые члены с данными: каталоги данных не имеют,
        а store-члены копируются как есть и состояние распаковщика не трогают.
        """
        order = self._file_order
        idx = self._order_index(fe)
        start = idx
        while start > 0 and order[start].solid:
            start -= 1
        end = idx
        while end + 1 < len(order) and order[end + 1].solid:
            end += 1

        cache = self._solid_cache.get(start)
        if cache is not None:
            return cache[idx]

        packed_parts = []
        sizes = []
        lz_members = []
        total = 0
        any_enc = False
        for k in range(start, end + 1):
            g = order[k]
            self._creature.stress(1, "rar3-solid-member")
            if g.is_dir or g.method == M_STORE or g.pack_size == 0:
                continue
            if g.unp_ver not in _SUPPORTED_UNP_VER:
                raise UnsupportedFeature(
                    "RAR3: compression version {0} is not supported".format(g.unp_ver))
            if g.encrypted:
                packed_parts.append(self._decrypt_member(g, g.name))
                any_enc = True
            else:
                packed_parts.append(self._read_pack(g))
            sizes.append(g.unp_size)
            lz_members.append(k)
            total += g.unp_size

        self._creature.stress(2 + (total >> 20), "rar3-solid-decompress")
        try:
            full = rar3_decompress_solid(packed_parts, sizes, self._creature) if lz_members else b""
        except CorruptArchive as e:
            if any_enc:
                raise self._unpack_failure(name, e)
            raise

        parts = {}
        pos = 0
        held = 0
        for k in range(start, end + 1):
            g = order[k]
            if k in lz_members:
                piece = full[pos:pos + g.unp_size]
                pos += g.unp_size
            elif g.is_dir:
                piece = b""
            elif g.encrypted:
                piece = self._decrypt_member(g, g.name)[:g.unp_size]
                held += len(piece)
            else:
                piece = self._read_pack(g)[:g.unp_size]
                held += len(piece)
            if g.crc is not None and self._cp.verify_crc and not g.is_dir:
                if (zlib.crc32(piece) & 0xFFFFFFFF) != g.crc:
                    if g.encrypted:
                        raise self._unpack_failure(g.name, "CRC mismatch")
                    raise CorruptArchive(
                        "RAR3 solid: CRC mismatch for {0!r}".format(g.name))
            parts[k] = piece
        # кэш держит распакованную группу, пока открыт архив: кортизол по факту
        # положенного, без учёта дельт
        self._creature.charge(len(full) + held, "rar3-solid-cache")
        self._solid_cache[start] = parts
        return parts[idx]


# флаги блока архива RAR 3.x
_MHD_SOLID = 0x0008
_MHD_PASSWORD = 0x0080


def _entry_of3(fe, hp=False):
    """Entry члена RAR 3.x. Метод: store или общий алгоритм RAR 2.9 (LZ или
    PPMd выбираются внутри потока, заголовок их не различает)."""
    name = fe.name.rstrip("/") if fe.is_dir else fe.name
    if fe.is_dir:
        return Entry(name=name, size_hint=fe.unp_size, is_dir=True,
                     kind=MemberKind.DIR, mtime=fe.mtime or 0, packed_size=0,
                     encrypted=hp)
    return Entry(name=name, size_hint=fe.unp_size, is_dir=False,
                 kind=MemberKind.FILE, mtime=fe.mtime or 0,
                 packed_size=fe.pack_size,
                 method="store" if fe.method == M_STORE else "rar3",
                 crc32=fe.crc, encrypted=bool(fe.encrypted) or hp)


class _Rar3StoreStream(MemberStream):
    """Store (метод 0x30): данные лежат как есть, отдаём с проверкой CRC."""

    def __init__(self, entry, creature, stream, offset, size, crc_checker):
        super().__init__(entry, creature)
        self._stream = stream
        self._offset = offset
        self._remaining = size
        self._crc = crc_checker
        self._pos = 0

    def _read_chunk(self, size):
        if self._remaining <= 0:
            self._crc.finalize()
            return b""
        n = min(size, self._remaining)
        self._stream.seek(self._offset + self._pos)
        data = self._stream.read(n)
        if not data:
            self._crc.finalize()
            return b""
        self._creature.stress(1, "rar3-store-chunk")
        self._creature.stress(len(data) >> KIB_SHIFT, "rar3-store-bytes")
        self._pos += len(data)
        self._remaining -= len(data)
        self._crc.update(data)
        if self._remaining <= 0:
            self._crc.finalize()
        return data


class _Rar3MemStream(MemberStream):
    """Готовые распакованные данные RAR3 в памяти."""

    def __init__(self, entry, creature, data):
        super().__init__(entry, creature)
        self._data = data
        self._off = 0

    def _read_chunk(self, size):
        if self._off >= len(self._data):
            return b""
        chunk = self._data[self._off:self._off + size]
        self._off += len(chunk)
        self._creature.stress(1, "rar3-mem-chunk")
        self._creature.stress(len(chunk) >> KIB_SHIFT, "rar3-mem")
        return chunk


def _unpack_block_head(dec):
    """crc16(2) + type(1) + flags(2) + size(2) из расшифрованного заголовка."""
    return struct.unpack("<HBHH", dec[:7])


def _u32(dec, off):
    return struct.unpack("<I", dec[off:off + 4])[0]


def _make_block(header_plain, add_size, data_offset):
    """Собрать Rar3Block из расшифрованного заголовка RAR3."""
    crc, btype, flags, hsize = struct.unpack("<HBHH", header_plain[:7])
    return Rar3Block(
        crc=crc, type=btype, flags=flags, head_size=hsize,
        data_size=add_size, header_offset=0, data_offset=data_offset,
        raw=header_plain)
