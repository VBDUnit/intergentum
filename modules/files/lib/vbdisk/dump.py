# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Дампы диска: сериализация тома в байты и обратно.

Конвейер сохранения:  том -> zlib(сжать) -> шифр(shake256/…) -> encrypt-then-MAC.
Конвейер загрузки:     проверить MAC -> расшифровать -> zlib(распаковать С ЛИМИТОМ).

Защита от зип-бомбы: распаковка потоковая, с жёстким потолком = заявленный размер
тома из заголовка (§13, поверхность «а»). Превышение -> отказ. Ключа нет ->
целостность через crc32 (детект случайной порчи), ключ есть -> keyed-BLAKE2b MAC.

Формат:  [header 64 байта][ciphertext payload_size][tag 32 байта]
"""

import struct
import zlib

from . import crypto
from . import vegetative
from .host import get_host
from .errors import CryptoError, MacError, IntegrityError, CortisolExceeded

DUMP_MAGIC = b"VBDUMP\x00\x01"       # 8 байт
DUMP_VERSION = 1
HEADER_SIZE = 64
TAG_SIZE = 32

FLAG_COMPRESSED = 1
FLAG_ENCRYPTED = 2
FLAG_KEYED = 4        # целостность через MAC (иначе crc32)


def _build_header(flags, cipher_id, vol_size, payload_size, salt, nonce):
    h = bytearray(HEADER_SIZE)
    h[0:8] = DUMP_MAGIC
    h[8] = DUMP_VERSION
    h[9] = flags
    h[10] = cipher_id
    h[11] = 0
    struct.pack_into("<Q", h, 12, vol_size)
    struct.pack_into("<Q", h, 20, payload_size)
    h[28:44] = salt
    h[44:60] = nonce
    return bytes(h)


def _parse_header(dump):
    if len(dump) < HEADER_SIZE + TAG_SIZE:
        raise CryptoError("dump is too small or damaged")
    if dump[0:8] != DUMP_MAGIC:
        raise CryptoError("not a VBDUMP dump (bad magic)")
    version = dump[8]
    flags = dump[9]
    cipher_id = dump[10]
    vol_size = struct.unpack_from("<Q", dump, 12)[0]
    payload_size = struct.unpack_from("<Q", dump, 20)[0]
    salt = bytes(dump[28:44])
    nonce = bytes(dump[44:60])
    return {
        "version": version, "flags": flags, "cipher_id": cipher_id,
        "vol_size": vol_size, "payload_size": payload_size,
        "salt": salt, "nonce": nonce,
    }


def peek_volume_size(dump) -> int:
    """Прочитать заявленный размер тома из заголовка (без расшифровки)."""
    return _parse_header(dump)["vol_size"]


def _zlib_decompress_bounded(comp: bytes, max_out: int, budget=None) -> bytes:
    """Потоковая распаковка с жёстким потолком max_out (защита от зип-бомбы).
    Если задан budget — растим буфер под кортизолом (CortisolExceeded на бомбе)."""
    d = zlib.decompressobj()
    limit = max_out + 64  # небольшой допуск на выравнивание
    cb = vegetative.ChargedBuffer(budget) if budget is not None else None
    out = bytearray() if cb is None else None
    remaining = comp
    while True:
        if remaining:
            chunk = d.decompress(remaining, 1 << 16)
            remaining = d.unconsumed_tail
        else:
            chunk = d.flush()
        if chunk:
            if cb is not None:
                cb.extend(chunk)          # кортизол ПЕРЕД ростом -> ловит бомбу
                grown = len(cb)
            else:
                out += chunk
                grown = len(out)
            if grown > limit:
                raise IntegrityError(
                    "decompression exceeded the declared size (%d): zip bomb or "
                    "damage" % max_out)
        if not remaining and not chunk:
            break
    return cb.take() if cb is not None else bytes(out)


class DumpWriter:
    """Потоковая сборка дампа: том подаётся кусками по порядку (feed), finish()
    отдаёт байты дампа. Сжатие идёт по ходу (zlib compressobj, уровень 6 — тот же
    поток, что у zlib.compress(…, 6)); шифрование и MAC — одним шагом в finish(),
    формат дампа не меняется. Без сжатия под открытый том выделяется один буфер."""

    def __init__(self, vol_size, *, master_key=None, password=None, compress=True,
                 cipher=crypto.DEFAULT_CIPHER):
        self.vol_size = int(vol_size)
        self.compress = bool(compress)
        self.master_key = master_key
        self.password = password
        self.cipher = cipher
        self._fed = 0
        if self.compress:
            self._z = zlib.compressobj(6)
            self._out = bytearray()
        else:
            self._z = None
            self._out = bytearray(self.vol_size)

    def feed(self, chunk) -> None:
        n = len(chunk)
        if self._fed + n > self.vol_size:
            raise ValueError("dump writer: more data than the declared volume size")
        if self._z is not None:
            self._out += self._z.compress(chunk)
        else:
            self._out[self._fed:self._fed + n] = chunk
        self._fed += n

    def finish(self) -> bytes:
        if self._fed != self.vol_size:
            raise ValueError("dump writer: got %d bytes, volume is %d"
                             % (self._fed, self.vol_size))
        if self._z is not None:
            self._out += self._z.flush()
            self._z = None
        payload = self._out
        self._out = None

        salt = b"\x00" * 16
        host = get_host()
        nonce = host.random_bytes(16)
        have_key = (self.master_key is not None) or (self.password is not None)

        k_enc = k_mac = None
        use_cipher = "off"
        if have_key:
            if self.password is not None:
                salt = host.random_bytes(16)
                master = crypto.key_from_password(self.password, salt)
            else:
                master = bytes(self.master_key)
            k_enc, k_mac = crypto.derive_subkeys(master)
            use_cipher = self.cipher if self.cipher in crypto.CIPHERS \
                else crypto.DEFAULT_CIPHER

        ct = crypto.encrypt(use_cipher, k_enc, nonce, payload) if have_key else payload
        del payload

        flags = 0
        if self.compress:
            flags |= FLAG_COMPRESSED
        if have_key and use_cipher != "off":
            flags |= FLAG_ENCRYPTED
        if have_key:
            flags |= FLAG_KEYED

        header = _build_header(flags, crypto.CIPHER_ID[use_cipher], self.vol_size,
                               len(ct), salt, nonce)
        if have_key:
            tag = crypto.mac(k_mac, header + ct, person=b"vbd-etm")
        else:
            tag = struct.pack("<I", zlib.crc32(ct, zlib.crc32(header)) & 0xFFFFFFFF) \
                .ljust(TAG_SIZE, b"\x00")
        return header + ct + tag


def save_dump(volume, *, master_key=None, password=None,
              compress=True, cipher=crypto.DEFAULT_CIPHER) -> bytes:
    """Сохранить том в дамп-байты.
    master_key/password — если заданы, дамп шифруется и защищается MAC; иначе —
    открытый дамп с crc32-целостностью."""
    w = DumpWriter(len(volume), master_key=master_key, password=password,
                   compress=compress, cipher=cipher)
    w.feed(volume)
    return w.finish()


def load_dump(dump, *, master_key=None, password=None, budget=None,
              max_memory=None) -> bytes:
    """Загрузить том из дамп-байтов. Проверяет целостность, расшифровывает,
    распаковывает с потолком (кортизол). Кидает MacError/IntegrityError/
    CortisolExceeded при порче/бомбе."""
    hdr = _parse_header(dump)
    payload_size = hdr["payload_size"]
    end = HEADER_SIZE + payload_size
    if len(dump) < end + TAG_SIZE:
        raise CryptoError("dump is truncated")
    header = dump[:HEADER_SIZE]
    ct = dump[HEADER_SIZE:end]
    tag = dump[end:end + TAG_SIZE]

    keyed = bool(hdr["flags"] & FLAG_KEYED)
    encrypted = bool(hdr["flags"] & FLAG_ENCRYPTED)
    compressed = bool(hdr["flags"] & FLAG_COMPRESSED)
    cipher = crypto.CIPHER_BY_ID.get(hdr["cipher_id"], "off")

    # --- вегетативка: кортизол на ЗАЯВЛЕННЫЙ размер (§13, поверхность «а») ---
    if budget is None:
        if max_memory is None:
            avail = get_host().ram_available()
            max_memory = int(avail * 0.5) if avail else 512 * 1024 * 1024
        budget = vegetative.Budget(vegetative.disk_limits(max_memory=max_memory))
    # сузить потолок кортизола до заявленного × margin: инфляция не превысит его
    budget.tighten_to_relative(hdr["vol_size"], margin=vegetative.DEFAULT.relative_margin)

    k_enc = k_mac = None
    if keyed:
        if master_key is None and password is None:
            raise CryptoError("dump is encrypted/authenticated: pass master_key= or "
                              "password=")
        if password is not None:
            master = crypto.key_from_password(password, hdr["salt"])
        else:
            master = bytes(master_key)
        k_enc, k_mac = crypto.derive_subkeys(master)
        if not crypto.mac_verify(k_mac, header + ct, tag, person=b"vbd-etm"):
            raise MacError("dump MAC mismatch: damaged dump or wrong key")
    else:
        want = struct.unpack_from("<I", tag, 0)[0]
        if crypto.crc32(header + ct) != want:
            raise IntegrityError("dump crc32 mismatch: the dump is damaged")

    payload = crypto.decrypt(cipher, k_enc, hdr["nonce"], ct) if encrypted else ct

    if compressed:
        volume = _zlib_decompress_bounded(payload, hdr["vol_size"], budget=budget)
    else:
        volume = payload

    if len(volume) != hdr["vol_size"]:
        raise IntegrityError("decompressed volume size (%d) != declared (%d)"
                             % (len(volume), hdr["vol_size"]))
    return volume
