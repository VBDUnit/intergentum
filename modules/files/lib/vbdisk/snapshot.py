# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Быстрый сырой снапшот тома для персистентности (автодамп + восстановление).

Идея (в отличие от save_dump): НЕ дешифруем и НЕ пересжимаем — копируем сырой
шифротекст как есть. Поэтому снапшот быстрый и годится в фоновый автодамп раз в
минуту. Ключ в снапшот НЕ пишется — только соль (не секрет) для key_source=password.

Снапшот несёт META-область (per-cluster version+tag) И том — они обязаны быть сняты
под ОДНИМ консистентным срезом, иначе кодек не расшифрует. Консистентность —
read-локом метаданных (Фаза A) либо заморозкой всех полос+метаданных (Фаза B):
на время memcpy писателей нет.

Формат:
  [заголовок 64Б: magic|ver|cipher_id|integrity|key_source|salt(16)|cluster_size|
                  meta_size|vol_size]
  [META как есть][том-шифротекст как есть]

Восстановление (забота ХОСТА при рестарте): mgr/Disk.restore_from_snapshot(bytes,
password=/key=). ephemeral не воспроизводится без сохранённого мастер-ключа (честно).

Либа отдаёт и принимает только байты. Запись в файл, атомарная публикация, ротация
.bak и периодический автодамп — забота хозяина (для автономного режима есть
vbdisk.standalone: save_snapshot_file / AutoSnapshot).
"""

import struct

from . import crypto
from . import layout
from .errors import CryptoError

SNAP_MAGIC = b"VBDSNAP1"
SNAP_VER = 1
SNAP_HEADER_SIZE = 64
_HFMT = "<8sBBBB16sIQQ"   # magic, ver, cipher_id, integrity, ks, salt, cluster_size, meta_size, vol_size


def build_header(cipher_id, integrity, key_source, salt, cluster_size,
                 meta_size, vol_size) -> bytes:
    s = bytes(salt)[:16].ljust(16, b"\x00")
    h = struct.pack(_HFMT, SNAP_MAGIC, SNAP_VER, cipher_id & 0xFF, integrity & 0xFF,
                    key_source & 0xFF, s, cluster_size, meta_size, vol_size)
    return h.ljust(SNAP_HEADER_SIZE, b"\x00")


def parse_header(blob) -> dict:
    if len(blob) < SNAP_HEADER_SIZE:
        raise CryptoError("snapshot is truncated (no header)")
    magic, ver, cid, integ, ks, salt, cs, msz, vsz = struct.unpack_from(_HFMT, blob, 0)
    if magic != SNAP_MAGIC:
        raise CryptoError("not a vbdisk snapshot (bad magic)")
    if ver != SNAP_VER:
        raise CryptoError("unsupported snapshot version: %d" % ver)
    if len(blob) < SNAP_HEADER_SIZE + msz + vsz:
        raise CryptoError("snapshot is truncated (body shorter than declared)")
    return {"cipher_id": cid, "integrity": integ, "key_source": ks, "salt": salt,
            "cluster_size": cs, "meta_size": msz, "vol_size": vsz}


def resolve_master_for_restore(hdr, password=None, key=None):
    """Воспроизвести мастер-ключ на восстановлении. Ключа в снапшоте нет — только
    соль; секрет приносит хост (пароль или сырой ключ)."""
    if hdr["cipher_id"] == 0 and hdr["integrity"] == 0:
        return None  # том не шифрован и без MAC — мастер не нужен
    ks = hdr["key_source"]
    if ks == layout.KS_PASSWORD:
        if not password:
            raise CryptoError("password-based snapshot: pass password= to restore it")
        pw = password.encode("utf-8") if isinstance(password, str) else bytes(password)
        return crypto.key_from_password(pw, hdr["salt"])
    # external или ephemeral — нужен сырой мастер-ключ от хоста
    if not key or len(bytes(key)) != layout.LIVE_KEY_SIZE:
        kind = "external" if ks == layout.KS_EXTERNAL else "ephemeral"
        raise CryptoError("%s-key snapshot: pass key= (the 32-byte master key)" % kind)
    return bytes(key)
