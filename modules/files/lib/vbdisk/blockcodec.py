# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
ClusterCodec — шифрование и целостность на уровне кластера (Этап 5b).

Дёргается ТОЛЬКО из Fat32.read_cluster/write_cluster, поэтому шифруются ровно
данные и директории (содержимое и имена файлов), а BPB/FSInfo/FAT остаются
открытыми — как незашифрованный заголовок у FDE. Это честный размен: в дампе ОЗУ
не найти содержимого/имён грепом, но структура (аллокация) видна.

Ключ живёт в памяти процесса, работающего с диском (с 0.12.0 его нет в разделяемой
памяти — там только отпечаток для проверки) — честная граница: защита «поднимает
стоимость извлечения из дампа памяти», не «делает невозможным».

Пер-кластерные метаданные (в отдельном регионе meta): [version u32][tag 16].
  - nonce = cluster || version  -> при каждой перезаписи version++ (нет повтора
    keystream у поточного шифра, §7 ресёрча);
  - tag: crc32 (уровень 1, дешёвый детект случайной порчи) либо keyed-BLAKE2b
    (уровень 3, opt-in), привязанный к (cluster||version).

version==0 означает «кластер ни разу не писался» -> хранится как есть (открытые
нули), decode возвращает сырьё. Это делает дамп/восстановление чистыми.
"""

import struct

from . import layout
from . import crypto
from .errors import IntegrityError, MacError

INTEGRITY_OFF = 0
INTEGRITY_CRC = 1
INTEGRITY_MAC = 2


class ClusterCodec:
    def __init__(self, key: bytes, meta_view,
                 cipher: str = "shake256", integrity: int = INTEGRITY_CRC):
        self.k_enc, self.k_mac = crypto.derive_subkeys(bytes(key))
        self.meta = meta_view
        self.cipher = cipher          # "off" -> только целостность, без шифра
        self.integrity = integrity

    def with_meta(self, meta_view) -> "ClusterCodec":
        """Тот же ключ/шифр/целостность над ДРУГОЙ областью метаданных (копией) —
        для работы длинных операций по срезу тома без замка."""
        c = ClusterCodec.__new__(ClusterCodec)
        c.k_enc, c.k_mac = self.k_enc, self.k_mac
        c.meta = meta_view
        c.cipher = self.cipher
        c.integrity = self.integrity
        return c

    # --- доступ к метаданным кластера ---

    def _mv(self, cluster):
        return cluster * layout.META_PER_CLUSTER

    def get_version(self, cluster: int) -> int:
        return struct.unpack_from("<I", self.meta, self._mv(cluster) + layout.META_OFF_VERSION)[0]

    def _set_version(self, cluster: int, v: int):
        struct.pack_into("<I", self.meta, self._mv(cluster) + layout.META_OFF_VERSION, v & 0xFFFFFFFF)

    def _get_tag(self, cluster: int) -> bytes:
        o = self._mv(cluster) + layout.META_OFF_TAG
        return bytes(self.meta[o:o + layout.META_TAG_SIZE])

    def _set_tag(self, cluster: int, tag: bytes):
        o = self._mv(cluster) + layout.META_OFF_TAG
        t = tag[:layout.META_TAG_SIZE].ljust(layout.META_TAG_SIZE, b"\x00")
        self.meta[o:o + layout.META_TAG_SIZE] = t

    # --- nonce и тег ---

    @staticmethod
    def _nonce(cluster: int, version: int) -> bytes:
        return struct.pack("<II", cluster, version).ljust(16, b"\x00")

    def _make_tag(self, cluster: int, version: int, plaintext: bytes) -> bytes:
        if self.integrity == INTEGRITY_CRC:
            return struct.pack("<I", crypto.crc32(plaintext)).ljust(layout.META_TAG_SIZE, b"\x00")
        if self.integrity == INTEGRITY_MAC:
            # привязка к (cluster||version) через person/salt
            person = b"vbd-clm"
            salt = struct.pack("<II", cluster, version).ljust(16, b"\x00")
            return crypto.mac(self.k_mac, plaintext, person=person, salt=salt,
                              digest_size=layout.META_TAG_SIZE)
        return b"\x00" * layout.META_TAG_SIZE

    def _check_tag(self, cluster: int, version: int, plaintext: bytes) -> None:
        if self.integrity == INTEGRITY_OFF:
            return
        want = self._get_tag(cluster)
        got = self._make_tag(cluster, version, plaintext)
        import hmac
        if not hmac.compare_digest(want, got):
            if self.integrity == INTEGRITY_MAC:
                raise MacError("cluster %d: MAC mismatch (tampered or damaged)" % cluster)
            raise IntegrityError("cluster %d is damaged (crc mismatch)" % cluster)

    # --- шифрование потока (или passthrough при cipher=off) ---

    def _enc(self, nonce, data):
        if self.cipher == "off":
            return bytes(data)
        return crypto.encrypt(self.cipher, self.k_enc, nonce, data)

    def _dec(self, nonce, data):
        if self.cipher == "off":
            return bytes(data)
        return crypto.decrypt(self.cipher, self.k_enc, nonce, data)

    # --- публичное: encode на запись, decode на чтение ---

    def encode(self, cluster: int, plaintext: bytes) -> bytes:
        """Зашифровать+пометить кластер на запись. Возвращает то, что ляжет в том
        (той же длины). Инкрементит version, пишет tag в метаданные."""
        version = self.get_version(cluster) + 1
        self._set_version(cluster, version)
        self._set_tag(cluster, self._make_tag(cluster, version, plaintext))
        return self._enc(self._nonce(cluster, version), plaintext)

    def decode(self, cluster: int, stored: bytes) -> bytes:
        """Расшифровать+проверить кластер на чтение. version==0 -> сырьё как есть."""
        version = self.get_version(cluster)
        if version == 0:
            return bytes(stored)          # ни разу не писался — открытые нули
        plaintext = self._dec(self._nonce(cluster, version), stored)
        self._check_tag(cluster, version, plaintext)
        return plaintext

    # --- уровень 2: MAC-чекпоинт над метаданными ФС ---

    def metadata_mac(self, vol, first_data_byte: int) -> bytes:
        """keyed-BLAKE2b над областью метаданных [0, first_data_byte): BPB/FSInfo/
        бэкап-бут/FAT. Тег кладётся в control-область (см. VirtualDisk.seal_metadata)."""
        region = bytes(vol[:first_data_byte])
        return crypto.mac(self.k_mac, region, person=b"vbd-meta", digest_size=32)
