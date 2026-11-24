# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar5_reader — ридер RAR5 (read-only).

Контейнер + листинг + store-извлечение готовы. Сжатие (RAR5 LZ + Huffman, метод 1-5)
и фильтры — отдельный слой (unpack5). Шифрование (AES-256) — отдельный слой.
"""

from .rar5_blocks import (
    Rar5Block, read_vint,
    read_block, RAR5_SIGNATURE, H_MAIN, H_FILE, H_ENDARC, H_ENCRYPTION,
)
import zlib
import struct
from .rar5_file import _parse_file_block5, parse_encryption_block
from .rar5_decoder import rar5_decompress, rar5_decompress_solid
from .blake2sp import blake2sp
from .rar5_crypto import (
    derive_key, check_password, decrypt_headers_hp, decrypt_file_data,
    tweak_crc32, tweak_digest, parse_crypt_record,
)
from ..base import Archive, MemberStream, Entry
from ...safety import MemberKind, link_target_escapes
from ...exceptions import CorruptArchive, UnsupportedFeature, PasswordRequired, BadPassword, MemberNotFound
from ...veg import KIB_SHIFT


def _check_algo(fe):
    """Версия алгоритма: 0 — RAR5, 1 — RAR7 (расширенные расстояния)."""
    if fe.method != 0 and fe.algo_ver > 1:
        raise UnsupportedFeature(
            "RAR5: compression algorithm version {0} is not supported".format(fe.algo_ver))
    return fe.algo_ver == 1
from ...safety.content_policy import ContentPolicy, Crc32Checker


class Rar5Archive(Archive):
    """Ридер RAR5."""

    def __init__(self, stream, creature, content_policy=None, password=None,
                 volumes=None):
        super().__init__(stream, creature, password=password)
        self._cp = content_policy or ContentPolicy(strict=True)
        self._by_name = {}
        self._file_order = []
        self._solid_cache = {}
        self._volumes = [stream] + (volumes or [])
        self._first_block = None    # первый блок после сигнатуры (читается лениво)
        self._order_map = None      # id члена → номер в порядке архива
        self._hp = False            # заголовки зашифрованы (-hp)
        # пароль подтверждён: заголовки -hp расшифровались и сошлись по CRC
        # (и по проверочному значению, если оно записано)
        self._pw_confirmed = False

    _FORMAT = "rar5"

    def _first(self):
        """Первый блок архива: ENCRYPTION при -hp, иначе MAIN. Читается без пароля."""
        if self._first_block is None:
            self._creature.stress(1, "rar5-first-block")
            self._stream.seek(0)
            if self._stream.read(8) != RAR5_SIGNATURE:
                raise CorruptArchive("RAR5: bad signature")
            self._first_block = read_block(self._stream, 8, self._creature)
            if self._first_block is None:
                raise CorruptArchive("RAR5: archive ends after the signature")
        return self._first_block

    @property
    def headers_encrypted(self):
        return self._first().type == H_ENCRYPTION

    @property
    def is_solid(self):
        first = self._first()
        if first.type == H_MAIN:
            arc_flags, _ = read_vint(first.raw, first.fields_pos)
            return bool(arc_flags & _MHD5_SOLID)
        if first.type == H_ENCRYPTION:
            # флаг solid — в зашифрованном основном заголовке; без пароля не
            # виден, с паролем — по членам
            if self._password is None:
                return None
            self._get_entries()
            return any(fe.solid for fe in self._file_order)
        return False

    def _scan_entries(self):
        self._stream.seek(0)
        sig = self._stream.read(8)
        if sig != RAR5_SIGNATURE:
            raise CorruptArchive("RAR5: bad signature")

        first = read_block(self._stream, 8, self._creature)
        if first is not None and first.type == H_ENCRYPTION:
            self._hp = True
            return self._scan_encrypted_headers(first)
        if len(self._volumes) > 1:
            return self._scan_multivolume()
        return self._scan_plain(8)

    def _scan_multivolume(self):
        """Многотомный скан RAR5: обойти все тома, склеить split-файлы в сегменты.
        Entry строится после скана: размер и CRC итоговые только на последнем томе."""
        members = []
        pending_split = None
        for vol_idx, vol in enumerate(self._volumes):
            vol.seek(0)
            vsig = vol.read(8)
            if vsig != RAR5_SIGNATURE:
                raise CorruptArchive(
                    "RAR5: bad signature of volume {0}".format(vol_idx))
            offset = 8
            while True:
                block = read_block(vol, offset, self._creature)
                if block is None or block.type == H_ENDARC:
                    break
                if block.type == H_FILE:
                    fe = _parse_file_block5(block, self._creature)
                    seg = (vol, fe.data_offset, fe.pack_size)
                    if fe.split_before and pending_split is not None:
                        pending_split.segments.append(seg)
                        pending_split.pack_size += fe.pack_size
                        pending_split.crc = fe.crc      # CRC в последнем куске
                    else:
                        fe.segments = [seg]
                        self._by_name[fe.name] = fe
                        self._file_order.append(fe)
                        members.append(fe)
                        pending_split = fe
                    if not fe.split_after:
                        pending_split = None
                nxt = block.next_offset()
                if nxt <= offset:
                    raise CorruptArchive("RAR5: block chain does not advance")
                offset = nxt
        return [_entry5(fe) for fe in members]

    def _scan_plain(self, offset):
        entries = []
        while True:
            block = read_block(self._stream, offset, self._creature)
            if block is None or block.type == H_ENDARC:
                break
            if block.type == H_ENCRYPTION:
                raise CorruptArchive("RAR5: unexpected encryption header in the middle of the archive")
            if block.type == H_FILE:
                fe = _parse_file_block5(block, self._creature)
                if fe.split_before or fe.split_after:
                    raise UnsupportedFeature(
                        "RAR5: member continues in another volume; pass the remaining volumes via volumes=")
                self._by_name[fe.name] = fe
                self._file_order.append(fe)
                entries.append(_entry5(fe))
            nxt = block.next_offset()
            if nxt <= offset:
                raise CorruptArchive("RAR5: block chain does not advance")
            offset = nxt
        return entries

    def _scan_encrypted_headers(self, enc_block):
        """Заголовки зашифрованы (-hp): каждый блок = IV(16)+заголовок(выровнен 16),
        свой CBC. Данные файлов — сырые в оригинале по data_offset, шифруются своим
        IV из CRYPT-записи (как при открытых заголовках)."""
        if self._password is None:
            raise PasswordRequired("RAR5: archive headers are encrypted")
        enc = parse_encryption_block(enc_block)
        if enc.check_value is not None and not check_password(
                self._password, enc.salt, enc.kdf_count, enc.check_value,
                self._creature):
            raise BadPassword("RAR5: wrong password")

        hdr_key, _ = derive_key(self._password, enc.salt, enc.kdf_count,
                                self._creature)
        # втягиваем ВЕСЬ файл — кортизол ДО чтения, по его длине
        self._stream.seek(0, 2)
        _all_len = max(self._stream.tell(), 0)
        self._creature.stress_field(_all_len, "rar5-hp-size")
        self._creature.charge(_all_len, "rar5-hp-buf")
        self._stream.seek(0)
        all_data = self._stream.read()
        blocks = decrypt_headers_hp(all_data, enc_block.next_offset(), hdr_key,
                                    self._creature)

        self._pw_confirmed = True
        entries = []
        for header_plain, htype, raw_data_offset, data_size in blocks:
            if htype == H_ENDARC:
                break
            if htype == H_FILE:
                blk = _rebuild_block(header_plain, raw_data_offset, data_size)
                fe = _parse_file_block5(blk, self._creature)
                self._by_name[fe.name] = fe
                self._file_order.append(fe)
                entries.append(_entry5(fe, hp=True))
        return entries

    def open_member(self, name):
        self._get_entries()
        fe = self._by_name.get(name)
        if fe is None:
            raise MemberNotFound(name)
        if fe.is_dir:
            raise CorruptArchive("RAR5: {0!r} is a directory".format(name))
        if fe.solid or self._starts_solid_group(fe):
            # член solid-группы (зашифрованный или нет): группа распаковывается
            # общим потоком один раз и кэшируется
            limited = getattr(self._creature, "decline_unbounded_solid", None)
            if limited is not None:
                limited()
            data = self._extract_solid5(fe, name)
            return _Rar5MemStream(_entry5(fe, self._hp), self._creature, data)

        if fe.encrypted:
            packed, hash_key, checked = self._decrypt_member(fe, name)
            extended = _check_algo(fe)
            try:
                if fe.method == 0:
                    out = packed[:fe.unp_size]
                else:
                    window_size = 0x20000 << fe.dict_size_exp
                    out = rar5_decompress(packed, fe.unp_size, window_size,
                                          self._creature, extended)
            except CorruptArchive as e:
                raise self._unpack_failure(fe, name, checked, e)
            if len(out) != fe.unp_size:
                raise self._unpack_failure(fe, name, checked, None)
            self._verify5(fe, out, name, hash_key, checked)
            return _Rar5MemStream(_entry5(fe, self._hp), self._creature, out)

        if fe.method == 0:
            self._creature.stress(1, "rar5-open-store")
            crc = Crc32Checker(fe.crc, name, self._cp) if fe.crc is not None else None
            return _Rar5StoreStream(
                _entry5(fe, self._hp), self._creature, self._stream,
                fe.data_offset, fe.pack_size, crc)

        # методы 1-5: LZ-распаковка
        extended = _check_algo(fe)
        packed = self._read_pack5(fe)
        window_size = 0x20000 << fe.dict_size_exp
        reserve = getattr(self._creature, "reserve_block_output", None)
        if reserve is not None:
            reserve(fe.unp_size)
        data = rar5_decompress(packed, fe.unp_size, window_size, self._creature, extended)
        if reserve is not None:
            self._creature.correct_block_output(fe.unp_size, len(data))
        self._verify5(fe, data, name, None)
        return _Rar5MemStream(_entry5(fe, self._hp), self._creature, data)

    def _order_index(self, fe):
        """Номер члена в порядке архива (карта строится один раз)."""
        if self._order_map is None:
            self._creature.stress(1 + (len(self._file_order) >> 4), "rar5-order-map")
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

    # ---- шифрование членов ----
    def _decrypt_member(self, fe, name):
        """Прочитать и расшифровать данные члена своим вектором из его записи
        шифрования. Вернуть (данные, ключ подмешивания или None, пароль
        подтверждён)."""
        if self._password is None:
            raise PasswordRequired("RAR5: member {0!r} is encrypted".format(name))
        if not fe.crypt_record:
            raise CorruptArchive("RAR5: no encryption record for {0!r}".format(name))
        enc = self._read_pack5(fe)
        packed, hash_key, checked = decrypt_file_data(
            self._password, fe.crypt_record, enc, self._creature)
        return packed, hash_key, checked or self._pw_confirmed

    def _unpack_failure(self, fe, name, checked, cause):
        """Ошибка распаковки расшифрованного члена. Пароль подтверждён — значит
        повреждены данные; не подтверждён — правда может быть неверный пароль."""
        if checked:
            detail = " ({0})".format(cause) if cause is not None else ""
            return CorruptArchive(
                "RAR5: damaged data in {0!r}; the password is correct{1}".format(name, detail))
        return BadPassword("RAR5: wrong password or damaged data ({0!r})".format(name))

    def _verify5(self, fe, data, name, hash_key, pw_checked=False):
        """Сверить CRC32 или BLAKE2sp; при подмешанных суммах — через ключ.
        Несовпадение подмешанной суммы при непроверенном пароле — BadPassword:
        другой ключ даёт другую сумму; при проверенном — повреждённые данные."""
        if not self._cp.verify_crc:
            return
        bad = BadPassword if hash_key is not None and not pw_checked else CorruptArchive
        if fe.crc is not None:
            crc = zlib.crc32(data) & 0xFFFFFFFF
            if hash_key is not None:
                crc = tweak_crc32(hash_key, crc)
            if crc != fe.crc:
                raise bad("RAR5: CRC mismatch for {0!r}".format(name))
        elif getattr(fe, "blake2sp", None) is not None:
            digest = blake2sp(data, self._creature)
            if hash_key is not None:
                digest = tweak_digest(hash_key, digest)
            if digest != fe.blake2sp:
                raise bad("RAR5: BLAKE2sp mismatch for {0!r}".format(name))

    def _read_pack5(self, fe):
        """Прочитать pack-данные, склеив сегменты из всех томов (multi-volume)."""
        # заявленный pack_size заряжает кортизол ДО материализации
        segs = getattr(fe, "segments", None)
        total = fe.pack_size if not segs else sum(sz for (_v, _o, sz) in segs)
        self._creature.charge(total, "rar5-pack-read")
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

    def _extract_solid5(self, fe, name):
        """Извлечь файл из solid-группы RAR5.

        Группа распаковывается при первом обращении целиком (общий словарь,
        последние расстояния, таблицы) и кэшируется. В поток идут только сжатые
        члены с данными; каталоги и store-члены — мимо распаковщика.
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

        packed_list = []
        sizes = []
        lz_members = []
        keys = {}                   # член → (ключ подмешивания, пароль подтверждён)
        total = 0
        max_dict_exp = 0
        extended = False
        for k in range(start, end + 1):
            g = order[k]
            self._creature.stress(1, "rar5-solid-member")
            if g.is_dir or g.method == 0 or g.pack_size == 0:
                continue
            extended = _check_algo(g) or extended
            if g.encrypted:
                # каждый член расшифровывается своим вектором, распаковывается
                # общим потоком группы
                plain, hkey, checked = self._decrypt_member(g, g.name)
                keys[k] = (hkey, checked)
                packed_list.append(plain)
            else:
                packed_list.append(self._read_pack5(g))
            sizes.append(g.unp_size)
            lz_members.append(k)
            total += g.unp_size
            if g.dict_size_exp > max_dict_exp:
                max_dict_exp = g.dict_size_exp
        window_size = 0x20000 << max_dict_exp

        self._creature.stress(2 + (total >> 20), "rar5-solid-decompress")
        try:
            full = (rar5_decompress_solid(packed_list, sizes, window_size,
                                          self._creature, extended)
                    if lz_members else b"")
        except CorruptArchive as e:
            if keys and not all(c for (_h, c) in keys.values()):
                raise BadPassword("RAR5: wrong password or damaged data (solid group of {0!r})".format(name))
            raise CorruptArchive("RAR5: damaged data in the solid group of {0!r}{1}: {2}".format(
                name, "; the password is correct" if keys else "", e))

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
                plain, hkey, checked = self._decrypt_member(g, g.name)
                keys[k] = (hkey, checked)
                piece = plain[:g.unp_size]
                held += len(piece)
            else:
                piece = self._read_pack5(g)[:g.unp_size]
                held += len(piece)
            if not g.is_dir:
                hkey, checked = keys.get(k, (None, False))
                self._verify5(g, piece, g.name, hkey, checked)
            parts[k] = piece
        # кэш держит распакованную группу, пока открыт архив: кортизол по факту
        # положенного, без учёта дельт
        self._creature.charge(len(full) + held, "rar5-solid-cache")
        self._solid_cache[start] = parts
        return parts[idx]


def _link_kind(fe):
    """Определить MemberKind по link_type файла (surfacing symlink/hardlink)."""
    lt = getattr(fe, "link_type", None)
    if lt in ("unix-symlink", "win-symlink", "junction"):
        return MemberKind.SYMLINK
    if lt == "hardlink":
        return MemberKind.HARDLINK
    return None


# флаги основного заголовка RAR5
_MHD5_SOLID = 0x0004


def _entry5(fe, hp=False):
    """Построить Entry: ссылки показываются (не материализуются); метод — store
    или алгоритм RAR5 / RAR7; CRC с ключом подмешивания — не CRC содержимого."""
    name = fe.name.rstrip("/") if fe.is_dir else fe.name
    encrypted = bool(fe.encrypted) or hp
    lk = _link_kind(fe)
    if lk is not None:
        target = getattr(fe, "link_target", None)
        return Entry(name=name, size_hint=fe.unp_size, is_dir=fe.is_dir, kind=lk,
                     mtime=fe.mtime or 0, link_target=target,
                     link_suspicious=link_target_escapes(target or "", fe.name),
                     packed_size=fe.pack_size, encrypted=encrypted)
    if fe.is_dir:
        return Entry(name=name, size_hint=fe.unp_size, is_dir=True,
                     kind=MemberKind.DIR, mtime=fe.mtime or 0, packed_size=0,
                     encrypted=encrypted)
    crc = fe.crc
    if fe.encrypted:
        rec = None
        if fe.crypt_record:
            try:
                rec = parse_crypt_record(fe.crypt_record)
            except CorruptArchive:
                rec = None
        if rec is None or rec.tweaked:
            crc = None
    if fe.method == 0:
        method = "store"
    else:
        method = "rar7" if fe.algo_ver == 1 else "rar5"
    return Entry(name=name, size_hint=fe.unp_size, is_dir=False,
                 kind=MemberKind.FILE, mtime=fe.mtime or 0,
                 packed_size=fe.pack_size, method=method, crc32=crc,
                 encrypted=encrypted)


class _Rar5StoreStream(MemberStream):
    """Store (метод 0): данные как есть, с проверкой CRC (если задан)."""

    def __init__(self, entry, creature, stream, offset, size, crc_checker):
        super().__init__(entry, creature)
        self._stream = stream
        self._offset = offset
        self._remaining = size
        self._crc = crc_checker
        self._pos = 0

    def _read_chunk(self, size):
        if self._remaining <= 0:
            if self._crc is not None:
                self._crc.finalize()
            return b""
        n = min(size, self._remaining)
        self._stream.seek(self._offset + self._pos)
        data = self._stream.read(n)
        if not data:
            if self._crc is not None:
                self._crc.finalize()
            return b""
        self._creature.stress(1, "rar5-store-chunk")
        self._creature.stress(len(data) >> KIB_SHIFT, "rar5-store-bytes")
        self._pos += len(data)
        self._remaining -= len(data)
        if self._crc is not None:
            self._crc.update(data)
            if self._remaining <= 0:
                self._crc.finalize()
        return data


class _Rar5MemStream(MemberStream):
    """Готовые распакованные данные в памяти (LZ уже отработал)."""

    def __init__(self, entry, creature, data):
        super().__init__(entry, creature)
        self._data = data
        self._off = 0

    def _read_chunk(self, size):
        if self._off >= len(self._data):
            return b""
        chunk = self._data[self._off:self._off + size]
        self._off += len(chunk)
        self._creature.stress(1, "rar5-mem-chunk")
        self._creature.stress(len(chunk) >> KIB_SHIFT, "rar5-mem")
        return chunk


def _rebuild_block(header_plain, raw_data_offset, data_size):
    """Собрать Rar5Block из расшифрованного заголовка -hp (crc+vint(hsize)+тело)."""
    crc = struct.unpack("<I", header_plain[:4])[0]
    hsize, p = read_vint(header_plain, 4)
    htype, p2 = read_vint(header_plain, p)
    hflags, p2 = read_vint(header_plain, p2)
    extra_size = 0
    dsize = 0
    if hflags & 0x0001:
        extra_size, p2 = read_vint(header_plain, p2)
    if hflags & 0x0002:
        dsize, p2 = read_vint(header_plain, p2)
    blk = Rar5Block(
        crc=crc, header_size=hsize, type=htype, flags=hflags,
        extra_size=extra_size, data_size=data_size,
        header_offset=0, header_data_start=p,
        data_offset=raw_data_offset, raw=header_plain, fields_pos=p2)
    return blk
