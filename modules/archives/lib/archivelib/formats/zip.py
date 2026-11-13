# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.zip — чтение ZIP.

Свой итеративный парсер. Устройство ZIP:
  [локальный заголовок + данные]* [central directory] [EOCD]
Central directory — индекс, EOCD в конце указывает на него. Читаем индекс, но
обязательно сверяем его с локальными заголовками: расхождение — главный приём
подмены (заголовки врут друг про друга).

Защита:
  * разбор каждой записи индекса — единица плюс упорство: индекс на 10 млн
    записей выжигает серотонин до материализации списка;
  * выдача члена — объём распакованных байт; инфляция кусками под кортизолом;
  * потоковая проверка CRC: не сошлось → CorruptArchive.

Zip64 и data descriptor поддержаны. Методы: store, deflate, bzip2, LZMA;
шифрование WinZip-AES и ZipCrypto. Deflate64 (метод 9) не поддержан.
"""

import struct

from .base import Archive, MemberStream, Entry
from ..safety import MemberKind
from ..safety.content_policy import ContentPolicy, Crc32Checker
from ..codec.pipeline import Passthrough
from ..codec.inflate import DeflateInflate, Bzip2Inflate, ZipLzmaInflate
from ..exceptions import (CorruptArchive, UnsupportedFeature, PasswordRequired,
                          BadPassword, MemberNotFound)
from ..veg import KIB_SHIFT
from .dostime import dos_to_unix
from ..crypto.schemes import WinZipAesScheme, ZipCryptoScheme

# сигнатуры
_SIG_LFH = b"PK\x03\x04"           # local file header
_SIG_CD = b"PK\x01\x02"            # central directory record
_SIG_EOCD = b"PK\x05\x06"          # end of central directory
_SIG_EOCD64 = b"PK\x06\x06"        # zip64 EOCD
_SIG_EOCD64_LOC = b"PK\x06\x07"    # zip64 EOCD locator

_EOCD_SIZE = 22
_MAX_COMMENT = 65535               # поле длины комментария 2 байта

# методы сжатия
_M_STORE = 0
_M_DEFLATE = 8
_M_DEFLATE64 = 9
_M_BZIP2 = 12
_M_LZMA = 14
_M_AES = 99                        # WinZip-AES: реальный метод в extra 0x9901

_FILTER_BY_METHOD = {
    _M_DEFLATE: DeflateInflate,
    _M_BZIP2: Bzip2Inflate,
    _M_LZMA: ZipLzmaInflate,
}

# флаг «зашифровано» в general purpose bit flag
_FLAG_ENCRYPTED = 0x0001
_FLAG_DATA_DESCRIPTOR = 0x0008


class _ZipEntry:
    """Внутренняя запись CD со всем, что нужно для выдачи члена."""
    __slots__ = ("name", "name_raw", "method", "comp_size", "uncomp_size", "crc",
                 "lfh_offset", "flag", "is_dir", "kind",
                 "aes_strength", "aes_method", "aes_version", "mtime", "dos_time")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class _ZipMemberStream(MemberStream):
    """Потоковая выдача члена: читает сжатые байты от data-offset, гонит через
    фильтр, заряжает объёмом, проверяет CRC потоково."""

    def __init__(self, entry, creature, stream, data_offset, comp_size,
                 filt, crc_checker):
        super().__init__(entry, creature)
        self._stream = stream
        self._data_off = data_offset
        self._comp_size = comp_size
        self._read_comp = 0
        self._filter = filt
        self._crc = crc_checker
        self._finished = False
        self._pending = bytearray()

    def _read_chunk(self, size):
        # отдать из буфера, если там уже есть распакованное
        while len(self._pending) < size and not self._finished:
            self._pump()
        if self._pending:
            out = bytes(self._pending[:size])
            del self._pending[:size]
            self._creature.release(len(out))
            return out
        return b""

    def _close(self):
        # неотданный остаток буфера живёт под кортизолом — отпустить
        if self._pending:
            self._creature.release(len(self._pending))
            self._pending = bytearray()

    def _pump(self):
        """Подтянуть ещё сжатых байт, прогнать через фильтр, накопить результат."""
        if self._filter.has_more:
            self._absorb(self._filter.feed(b""))
            return
        remaining = self._comp_size - self._read_comp
        if remaining <= 0:
            tail = self._filter.finish()
            self._finished = True
            if tail:
                self._absorb(tail)
            else:
                self._crc.finalize()          # конец члена — сверяем CRC
            return
        want = min(1 << 16, remaining)
        self._stream.seek(self._data_off + self._read_comp)
        raw = self._stream.read(want)
        if len(raw) < want:
            raise CorruptArchive(
                "zip: compressed data of member {0!r} is truncated".format(self._entry.name))
        self._read_comp += len(raw)
        out = self._filter.feed(raw)
        self._absorb(out)

    def _absorb(self, out):
        if not out:
            return
        # объём выданных байт → серотонин: единица за кусок и за КиБ
        self._creature.stress(1, "zip-inflate-chunk")
        self._creature.stress(len(out) >> KIB_SHIFT, "zip-inflate-bytes")
        self._crc.update(out)
        self._creature.charge(len(out), "zip-pending")
        self._pending += out


class _MemoryMemberStream(MemberStream):
    """Выдаёт член из УЖЕ РАСШИФРОВАННОГО in-memory буфера сжатых данных, прогоняя
    через фильтр инфляции. Для шифрованных членов (WinZip-AES/ZipCrypto), где весь
    зашифрованный блок читается и дешифруется целиком (HMAC-проверка до выдачи)."""

    def __init__(self, entry, creature, comp_data, filt, crc_checker,
                 weak_password_check=False):
        super().__init__(entry, creature)
        self._weak_pw = weak_password_check
        self._comp = comp_data
        self._pos = 0
        self._filter = filt
        self._crc = crc_checker
        self._finished = False
        self._pending = bytearray()

    def _read_chunk(self, size):
        try:
            while len(self._pending) < size and not self._finished:
                self._pump()
        except CorruptArchive as e:
            if self._weak_pw:
                raise BadPassword("zip: wrong password or damaged data ({0!r}: {1})".format(
                    self._entry.name, e))
            raise
        if self._pending:
            out = bytes(self._pending[:size])
            del self._pending[:size]
            self._creature.release(len(out))
            return out
        return b""

    def _close(self):
        # неотданный остаток буфера живёт под кортизолом — отпустить
        if self._pending:
            self._creature.release(len(self._pending))
            self._pending = bytearray()

    def _pump(self):
        if self._filter.has_more:
            self._absorb(self._filter.feed(b""))
            return
        if self._pos >= len(self._comp):
            tail = self._filter.finish()
            self._finished = True
            if tail:
                self._absorb(tail)
            else:
                self._crc.finalize()
            return
        chunk = self._comp[self._pos:self._pos + (1 << 16)]
        self._pos += len(chunk)
        self._absorb(self._filter.feed(chunk))

    def _absorb(self, out):
        if not out:
            return
        self._creature.stress(1, "zip-dec-chunk")
        self._creature.stress(len(out) >> KIB_SHIFT, "zip-dec-bytes")
        self._crc.update(out)
        self._creature.charge(len(out), "zip-pending")
        self._pending += out


class ZipArchive(Archive):

    _FORMAT = "zip"

    def __init__(self, stream, creature, content_policy=None, password=None):
        super().__init__(stream, creature, password=password)
        self._cp = content_policy or ContentPolicy(strict=True)
        self._zentries = None
        self._comment_len = 0

    def _scan_entries(self):
        stream = self._stream
        size = stream.size()
        eocd_offset, cd_offset, cd_size, cd_count = self._find_eocd(stream, size)

        # данные после EOCD (и его комментария) — аномалия
        if size is not None:
            self._cp.check_no_trailing_data(eocd_offset + _EOCD_SIZE + self._comment_len, size)

        # читаем CD как авторитетный индекс
        entries = []
        zentries = []
        stream.seek(cd_offset)
        pos = cd_offset
        for _ in range(cd_count):
            # разбор каждой записи — процесс со страхом
            self._creature.stress(1, "zip-cd-record")
            stream.seek(pos)
            sig = stream.read(4)
            if sig != _SIG_CD:
                raise CorruptArchive("zip: bad central directory record signature")
            fixed = stream.read(42)
            if len(fixed) < 42:
                raise CorruptArchive("zip: truncated central directory record")
            (ver_made, ver_need, flag, method, mtime, mdate, crc,
             comp_size, uncomp_size, name_len, extra_len, comment_len,
             disk_start, int_attr, ext_attr, lfh_off) = struct.unpack(
                "<HHHHHHIIIHHHHHII", fixed)

            # заряд за длины полей до чтения
            self._creature.stress(1 + (name_len >> 4), "zip-cd-name")
            name_raw = stream.read(name_len)
            extra_raw = stream.read(extra_len)
            stream.read(comment_len)
            name = self._decode_name(name_raw, flag)

            # zip64: реальные размеры/смещение могут быть в extra-поле
            comp_size, uncomp_size, lfh_off = self._apply_zip64(
                extra_raw, comp_size, uncomp_size, lfh_off)

            is_dir = name.endswith("/")
            aes_strength = aes_method = aes_version = None
            if method == _M_AES:
                aes_strength, aes_method, aes_version = self._parse_aes_extra(extra_raw)
            ze = _ZipEntry(
                name=name, name_raw=bytes(name_raw), method=method, comp_size=comp_size,
                uncomp_size=uncomp_size, crc=crc, lfh_offset=lfh_off,
                flag=flag, is_dir=is_dir,
                kind=MemberKind.DIR if is_dir else MemberKind.FILE,
                aes_strength=aes_strength, aes_method=aes_method, aes_version=aes_version,
                mtime=dos_to_unix(mdate, mtime), dos_time=mtime)
            zentries.append(ze)
            entries.append(ze_to_entry(ze))

            pos += 46 + name_len + extra_len + comment_len

        # данные членов не перекрываются: нижняя оценка записи — фиксированная
        # часть локального заголовка, имя (обязано совпасть с индексом) и сжатые
        # данные; всё это кончается не дальше начала индекса
        self._creature.stress(len(zentries) >> 4, "zip-overlap-check")
        self._cp.check_no_overlap(
            [(ze.lfh_offset, 30 + len(ze.name_raw) + ze.comp_size) for ze in zentries],
            cd_offset)

        self._zentries = {ze.name: ze for ze in zentries}
        return entries

    def open_member(self, name):
        self._get_entries()
        ze = self._zentries.get(name) or self._zentries.get(name + "/")
        if ze is None:
            raise MemberNotFound(name)
        if ze.is_dir:
            raise CorruptArchive("cannot open a directory as a stream: {0!r}".format(name))
        if ze.method == _M_AES:
            return self._open_aes_member(ze, name)
        if ze.flag & _FLAG_ENCRYPTED:
            # legacy ZipCrypto
            return self._open_zipcrypto_member(ze, name)

        self._creature.stress(1, "zip-open-member")

        # читаем локальный заголовок и сверяем с индексом (content_policy)
        data_offset = self._read_and_verify_lfh(ze)

        # строим фильтр по методу
        filt = self._make_filter(ze)
        crc_checker = Crc32Checker(ze.crc, name, self._cp)
        return _ZipMemberStream(
            ze_to_entry(ze), self._creature, self._stream,
            data_offset, ze.comp_size, filt, crc_checker)

    def _parse_aes_extra(self, extra_raw):
        """Разобрать WinZip-AES extra-поле (id 0x9901): вернуть (strength,
        real_method, vendor_version). Версия 2 (AE-2) обнуляет CRC: целостность
        держит только HMAC."""
        i = 0
        while i + 4 <= len(extra_raw):
            hid, hlen = struct.unpack("<HH", extra_raw[i:i + 4])
            body = extra_raw[i + 4:i + 4 + hlen]
            if hid == 0x9901 and len(body) >= 7:
                # version(2) vendor(2)="AE" strength(1) method(2)
                version = struct.unpack("<H", body[0:2])[0]
                strength = body[4]
                real_method = struct.unpack("<H", body[5:7])[0]
                return strength, real_method, version
            i += 4 + hlen
        raise CorruptArchive("WinZip-AES: extra field 0x9901 missing")

    def _open_aes_member(self, ze, name):
        if self._password is None:
            raise PasswordRequired("zip: member {0!r} is encrypted (WinZip-AES)".format(name))
        self._creature.stress(1, "zip-aes-open")
        data_offset = self._read_and_verify_lfh(ze)

        scheme = WinZipAesScheme(ze.aes_strength)
        salt_len = scheme.salt_len
        # структура зашифрованных данных: salt || pv(2) || ciphertext || auth(10)
        self._stream.seek(data_offset)
        blob = self._stream.read(ze.comp_size)
        if len(blob) < salt_len + 2 + 10:
            raise CorruptArchive("WinZip-AES: data shorter than the encryption header")
        salt = blob[:salt_len]
        pv = blob[salt_len:salt_len + 2]
        auth = blob[-10:]
        ciphertext = blob[salt_len + 2:-10]

        keys = scheme.derive_key(self._password, {"salt": salt, "pv": pv},
                                 creature=self._creature)
        plaintext_comp = scheme.decrypt(keys, ciphertext, auth_code=auth,
                                        creature=self._creature)
        # теперь plaintext_comp — это сжатые реальным методом данные; инфлируем
        inner = _ZipEntry(name=ze.name, method=ze.aes_method, comp_size=len(plaintext_comp),
                          uncomp_size=ze.uncomp_size, crc=ze.crc, lfh_offset=0,
                          flag=0, is_dir=False, kind=ze.kind)
        filt = self._make_filter(inner)
        # AE-2 обнуляет CRC намеренно: сверять нечего, HMAC уже сверен выше
        crc_checker = Crc32Checker(None if ze.aes_version == 2 else ze.crc, name, self._cp)
        return _MemoryMemberStream(ze_to_entry(ze), self._creature,
                                   plaintext_comp, filt, crc_checker)

    def _open_zipcrypto_member(self, ze, name):
        if self._password is None:
            raise PasswordRequired("zip: member {0!r} is encrypted (ZipCrypto)".format(name))
        self._creature.stress(1, "zip-zipcrypto-open")
        data_offset = self._read_and_verify_lfh(ze)
        self._stream.seek(data_offset)
        blob = self._stream.read(ze.comp_size)
        scheme = ZipCryptoScheme()
        # проверочный байт (APPNOTE 6.1.6): старший байт CRC, а при data
        # descriptor (бит 3) — старший байт DOS-времени: CRC ещё неизвестен,
        # когда пишется заголовок шифрования
        if ze.flag & _FLAG_DATA_DESCRIPTOR:
            check = (ze.dos_time >> 8) & 0xFF
        else:
            check = (ze.crc >> 24) & 0xFF
        plaintext_comp = scheme.decrypt(self._password, blob, check_byte=check,
                                        creature=self._creature)
        inner = _ZipEntry(name=ze.name, method=ze.method, comp_size=len(plaintext_comp),
                          uncomp_size=ze.uncomp_size, crc=ze.crc, lfh_offset=0,
                          flag=0, is_dir=False, kind=ze.kind)
        filt = self._make_filter(inner)
        crc_checker = Crc32Checker(ze.crc, name, self._cp)
        # проверочный байт ZipCrypto пропускает чужой пароль с вероятностью
        # 1/256: сбой распаковки или CRC значит неверный пароль либо порчу
        return _MemoryMemberStream(ze_to_entry(ze), self._creature,
                                   plaintext_comp, filt, crc_checker,
                                   weak_password_check=True)

    # ---- разбор EOCD / поиск CD ----
    def _find_eocd(self, stream, size):
        """Найти EOCD с конца файла (учитывая комментарий до 64 КиБ) и, если есть,
        zip64 EOCD. Вернуть (eocd_offset, cd_offset, cd_size, cd_count)."""
        if size is None:
            # источник без перехода назад: ZIP так не читается (индекс в конце)
            raise UnsupportedFeature(
                "zip requires a seekable source (central directory is at the end)")
        tail_len = min(size, _EOCD_SIZE + _MAX_COMMENT)
        stream.seek(size - tail_len)
        tail = stream.read(tail_len)

        # EOCD — запись, чей комментарий доходит ровно до конца файла. Сигнатура
        # может встретиться и в данных (несжатый ZIP внутри ZIP), это не EOCD.
        # Две записи, обе сходящиеся с концом файла, — подмена: читатели
        # разойдутся в том, какая настоящая.
        self._creature.stress(1 + (tail_len >> 10), "zip-eocd-search")
        valid = []
        pos = tail.rfind(_SIG_EOCD)
        while pos >= 0:
            if pos + _EOCD_SIZE <= tail_len:
                clen = struct.unpack_from("<H", tail, pos + 20)[0]
                if pos + _EOCD_SIZE + clen == tail_len:
                    valid.append(pos)
            pos = tail.rfind(_SIG_EOCD, 0, pos)
        if not valid:
            raise CorruptArchive("zip: end of central directory not found")
        self._cp.check_single_eocd(len(valid))
        idx = valid[0]
        self._comment_len = tail_len - idx - _EOCD_SIZE

        eocd_offset = size - tail_len + idx
        fields = tail[idx + 4:idx + _EOCD_SIZE]
        if len(fields) < _EOCD_SIZE - 4:
            raise CorruptArchive("zip: truncated end of central directory")
        (disk, cd_disk, disk_entries, total_entries, cd_size, cd_offset,
         comment_len) = struct.unpack("<HHHHIIH", fields[:18])

        # zip64: маркеры 0xFFFF/0xFFFFFFFF → реальные значения в zip64 EOCD
        if (total_entries == 0xFFFF or cd_offset == 0xFFFFFFFF
                or cd_size == 0xFFFFFFFF):
            cd_offset, cd_size, total_entries = self._find_zip64_eocd(
                stream, size, eocd_offset)

        if cd_offset + cd_size > size:
            raise CorruptArchive("zip: central directory extends beyond end of file")
        return eocd_offset, cd_offset, cd_size, total_entries

    def _find_zip64_eocd(self, stream, size, eocd_offset):
        """Разобрать zip64 EOCD locator (перед классическим EOCD) и сам zip64 EOCD."""
        loc_off = eocd_offset - 20
        if loc_off < 0:
            raise CorruptArchive("zip64: no room for end of central directory locator")
        stream.seek(loc_off)
        loc = stream.read(20)
        if loc[:4] != _SIG_EOCD64_LOC:
            raise CorruptArchive("zip64: end of central directory locator missing")
        eocd64_off = struct.unpack("<Q", loc[8:16])[0]
        stream.seek(eocd64_off)
        rec = stream.read(56)
        if rec[:4] != _SIG_EOCD64:
            raise CorruptArchive("zip64: bad end of central directory record")
        total_entries = struct.unpack("<Q", rec[32:40])[0]
        cd_size = struct.unpack("<Q", rec[40:48])[0]
        cd_offset = struct.unpack("<Q", rec[48:56])[0]
        return cd_offset, cd_size, total_entries

    def _apply_zip64(self, extra_raw, comp_size, uncomp_size, lfh_off):
        """Разобрать zip64 extra-поле (id 0x0001), подставить реальные значения на
        месте маркеров 0xFFFFFFFF."""
        i = 0
        while i + 4 <= len(extra_raw):
            hid, hlen = struct.unpack("<HH", extra_raw[i:i + 4])
            body = extra_raw[i + 4:i + 4 + hlen]
            if hid == 0x0001:
                off = 0
                if uncomp_size == 0xFFFFFFFF and off + 8 <= len(body):
                    uncomp_size = struct.unpack("<Q", body[off:off + 8])[0]; off += 8
                if comp_size == 0xFFFFFFFF and off + 8 <= len(body):
                    comp_size = struct.unpack("<Q", body[off:off + 8])[0]; off += 8
                if lfh_off == 0xFFFFFFFF and off + 8 <= len(body):
                    lfh_off = struct.unpack("<Q", body[off:off + 8])[0]; off += 8
            i += 4 + hlen
        return comp_size, uncomp_size, lfh_off

    def _read_and_verify_lfh(self, ze):
        """Прочитать LFH члена, сверить ключевые поля с CD, вернуть смещение
        начала сжатых данных."""
        stream = self._stream
        stream.seek(ze.lfh_offset)
        head = stream.read(30)
        if head[:4] != _SIG_LFH:
            raise CorruptArchive(
                "zip: local header signature missing for member {0!r}".format(ze.name))
        (ver, flag, method, mtime, mdate, crc, comp_size, uncomp_size,
         name_len, extra_len) = struct.unpack("<HHHHHIIIHH", head[4:30])

        lfh_name = stream.read(name_len)
        lfh_extra = stream.read(extra_len)
        # zip64: локальный заголовок тоже прячет размеры за маркерами 0xFFFFFFFF
        comp_size, uncomp_size, _ = self._apply_zip64(lfh_extra, comp_size, uncomp_size, 0)

        # сверка локального заголовка с индексом. data descriptor (бит флагов 3)
        # разрешает LFH нести нули в crc/размерах — тогда авторитет за CD.
        has_dd = bool(ze.flag & _FLAG_DATA_DESCRIPTOR)
        is_aes = (ze.method == _M_AES)
        self._cp.check_field_agreement(
            "method", method, ze.method, ze.name)
        # имя в локальном заголовке обязано совпадать с индексом: иначе один
        # распаковщик увидит одно имя, другой — другое
        if ze.name_raw is not None:
            self._cp.check_field_agreement(
                "name", bytes(lfh_name), ze.name_raw, ze.name)
        if not has_dd and not is_aes:
            # AES (AE-2) законно обнуляет crc/размеры в LFH — сверять нельзя
            self._cp.check_field_agreement("crc", crc, ze.crc, ze.name)
            self._cp.check_field_agreement(
                "comp_size", comp_size, ze.comp_size, ze.name)

        return ze.lfh_offset + 30 + name_len + extra_len

    def _make_filter(self, ze):
        if ze.method == _M_STORE:
            return Passthrough(self._creature)
        cls = _FILTER_BY_METHOD.get(ze.method)
        if cls is None:
            if ze.method == _M_DEFLATE64:
                raise UnsupportedFeature("zip: deflate64 (method 9) is not supported")
            raise UnsupportedFeature(
                "zip: compression method {0} is not supported".format(ze.method))
        return cls(self._creature)

    @staticmethod
    def _decode_name(raw, flag):
        # bit 11 = имя в UTF-8; иначе исторически cp437, но utf-8 с
        # surrogateescape безопасно и обратимо
        if flag & 0x0800:
            return raw.decode("utf-8", "surrogateescape")
        return raw.decode("utf-8", "surrogateescape")


# номер метода ZIP (APPNOTE 4.4.5) → имя
_METHOD_NAMES = {
    _M_STORE: "store", _M_DEFLATE: "deflate", _M_DEFLATE64: "deflate64",
    _M_BZIP2: "bzip2", _M_LZMA: "lzma", 93: "zstd", 95: "xz", 98: "ppmd",
}


def ze_to_entry(ze):
    encrypted = bool(ze.flag & _FLAG_ENCRYPTED) or ze.method == _M_AES
    real = ze.aes_method if ze.method == _M_AES else ze.method
    crc = ze.crc
    if ze.method == _M_AES and (ze.aes_version == 2 or not crc):
        crc = None          # AE-2 обнуляет CRC: целостность держит HMAC
    if ze.is_dir:
        method = None
        crc = None
    else:
        method = _METHOD_NAMES.get(real, "method-{0}".format(real))
    return Entry(name=ze.name.rstrip("/") if ze.is_dir else ze.name,
                 size_hint=ze.uncomp_size, is_dir=ze.is_dir, kind=ze.kind,
                 mtime=ze.mtime or 0, packed_size=ze.comp_size, method=method,
                 crc32=crc, encrypted=encrypted)
