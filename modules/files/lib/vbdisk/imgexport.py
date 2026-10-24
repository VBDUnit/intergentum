# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Экспорт/импорт образа тома в форматы, читаемые обычным софтом.

Наш том — это уже СЫРОЙ FAT32-образ (BPB+FAT+данные, байт-в-байт как на флешке).
Такой образ из коробки открывают WinRAR/7-Zip и `mount -o loop`. Форматы:

  - RawImage(.img)            — голый том. WinRAR/7-Zip/loop-mount сразу.
  - RawImage(partitioned=True)— том + MBR (один FAT32-раздел, LBA-выравнивание 1 МБ).
  - VhdImage(.vhd)            — partitioned-образ + 512-байтный VHD-футер (fixed).
                               Windows монтирует нативно (Проводник, Mount-DiskImage).

decrypt=True (дефолт) — расшифрованный том (читается чужим софтом).
decrypt=False — сырой шифротекст (для инспекции/переноса; обычный софт НЕ откроет).

Без дублирования: VhdImage вызывает логику RawImage(partitioned=True). Импорт —
АВТОДЕТЕКТ (VHD по футеру -> MBR-раздел -> голый том); ISO не поддерживается (это
ISO 9660 для оптики, не FAT32).
"""

import struct
from abc import ABC, abstractmethod

from .host import get_host

SECTOR = 512
MBR_ALIGN_LBA = 2048            # старт раздела на 1 МБ (стандартное выравнивание)
BPB_HIDDSEC_OFF = 28           # BPB_HiddSec (u32) — число скрытых секторов до раздела
VHD_COOKIE = b"conectix"


# ---------------------------------------------------------------- MBR

def _fix_hiddsec(volume: bytearray, value: int) -> None:
    struct.pack_into("<I", volume, BPB_HIDDSEC_OFF, value)


def _build_mbr(vol_sectors: int, start_lba: int = MBR_ALIGN_LBA) -> bytes:
    mbr = bytearray(SECTOR)
    off = 446                                  # таблица разделов
    mbr[off] = 0x00                            # status: не загрузочный
    mbr[off + 1:off + 4] = b"\xFE\xFF\xFF"     # CHS first (переполнение -> ОС берёт LBA)
    mbr[off + 4] = 0x0C                        # тип: FAT32 LBA
    mbr[off + 5:off + 8] = b"\xFE\xFF\xFF"     # CHS last
    struct.pack_into("<I", mbr, off + 8, start_lba)     # LBA первого сектора раздела
    struct.pack_into("<I", mbr, off + 12, vol_sectors)  # число секторов раздела
    mbr[510] = 0x55
    mbr[511] = 0xAA
    return bytes(mbr)


def _parse_mbr_partition(blob):
    """(start_lba, sectors) первого FAT32-раздела или None."""
    if len(blob) < SECTOR or blob[510] != 0x55 or blob[511] != 0xAA:
        return None
    for i in range(4):
        off = 446 + i * 16
        if blob[off + 4] in (0x0B, 0x0C):      # FAT32 / FAT32 LBA
            start = struct.unpack_from("<I", blob, off + 8)[0]
            secs = struct.unpack_from("<I", blob, off + 12)[0]
            if start > 0 and secs > 0:
                return start, secs
    return None


# ---------------------------------------------------------------- VHD footer

def _vhd_chs(total_sectors: int):
    """CHS по алгоритму спецификации Microsoft VHD."""
    if total_sectors > 65535 * 16 * 255:
        total_sectors = 65535 * 16 * 255
    if total_sectors >= 65535 * 16 * 63:
        spt = 255; heads = 16
        cth = total_sectors // spt
    else:
        spt = 17
        cth = total_sectors // spt
        heads = (cth + 1023) // 1024
        if heads < 4:
            heads = 4
        if cth >= heads * 1024 or heads > 16:
            spt = 31; heads = 16; cth = total_sectors // spt
        if cth >= heads * 1024:
            spt = 63; heads = 16; cth = total_sectors // spt
    cyl = cth // heads
    return cyl, heads, spt


def _build_vhd_footer(total_size: int, now_unix: float, unique_id: bytes) -> bytes:
    cyl, heads, spt = _vhd_chs(total_size // SECTOR)
    f = bytearray(512)
    f[0:8] = VHD_COOKIE
    struct.pack_into(">I", f, 8, 0x00000002)                    # features
    struct.pack_into(">I", f, 12, 0x00010000)                   # file format version
    struct.pack_into(">Q", f, 16, 0xFFFFFFFFFFFFFFFF)           # data offset (fixed)
    struct.pack_into(">I", f, 24, (int(now_unix) - 946684800) & 0xFFFFFFFF)  # с 2000-01-01
    f[28:32] = b"vbdk"                                          # creator app
    struct.pack_into(">I", f, 32, 0x00010000)                  # creator version
    f[36:40] = b"Wi2k"                                         # creator host OS
    struct.pack_into(">Q", f, 40, total_size)                  # original size
    struct.pack_into(">Q", f, 48, total_size)                  # current size
    struct.pack_into(">H", f, 56, cyl & 0xFFFF)                # cylinders
    f[58] = heads & 0xFF
    f[59] = spt & 0xFF
    struct.pack_into(">I", f, 60, 2)                           # disk type: fixed
    f[68:84] = bytes(unique_id)[:16].ljust(16, b"\x00")         # unique id
    struct.pack_into(">I", f, 64, 0)                           # checksum=0 для расчёта
    struct.pack_into(">I", f, 64, (~sum(f)) & 0xFFFFFFFF)      # checksum
    return bytes(f)


def _vhd_footer_valid(footer: bytes) -> bool:
    if len(footer) != 512 or footer[0:8] != VHD_COOKIE:
        return False
    stored = struct.unpack_from(">I", footer, 64)[0]
    tmp = bytearray(footer)
    struct.pack_into(">I", tmp, 64, 0)
    return ((~sum(tmp)) & 0xFFFFFFFF) == stored


# ---------------------------------------------------------------- форматы

class DiskImageFormat(ABC):
    """Контейнер образа вокруг сырого FAT32-тома. Чтобы не копировать большой том
    лишний раз, образ собирается В ОДНОМ буфере: allocate() выделяет весь образ,
    вызывающий пишет том в out[vol_off:vol_off+vol_len], finish() дописывает
    обвязку (MBR/футер, BPB_HiddSec). wrap() — то же для готового тома."""
    extension = ""

    @abstractmethod
    def frame(self, vol_len: int):
        """(prefix_len, suffix_len) — сколько байтов обвязки до и после тома."""

    def finish(self, out, vol_off: int, vol_len: int) -> None:
        """Дописать обвязку в out (том уже на месте)."""

    def allocate(self, vol_len: int):
        p, s = self.frame(vol_len)
        return bytearray(p + vol_len + s), p

    def wrap(self, volume) -> bytes:
        out, off = self.allocate(len(volume))
        out[off:off + len(volume)] = volume
        self.finish(out, off, len(volume))
        return bytes(out)


class RawImage(DiskImageFormat):
    extension = ".img"

    def __init__(self, partitioned: bool = False):
        self.partitioned = partitioned

    def frame(self, vol_len):
        return (MBR_ALIGN_LBA * SECTOR if self.partitioned else 0), 0

    def finish(self, out, vol_off, vol_len):
        if not self.partitioned:
            return
        mv = memoryview(out)
        try:
            _fix_hiddsec(mv[vol_off:vol_off + vol_len], MBR_ALIGN_LBA)   # раздел не с 0
        finally:
            mv.release()
        out[0:SECTOR] = _build_mbr(vol_len // SECTOR)     # дальше нули до 1 МБ


class VhdImage(DiskImageFormat):
    extension = ".vhd"
    _inner = RawImage(partitioned=True)               # переиспользуем MBR-логику

    def frame(self, vol_len):
        p, _s = self._inner.frame(vol_len)
        return p, SECTOR

    def finish(self, out, vol_off, vol_len):
        self._inner.finish(out, vol_off, vol_len)
        inner_len = vol_off + vol_len
        host = get_host()
        out[inner_len:inner_len + SECTOR] = _build_vhd_footer(
            inner_len, host.now_unix(), host.random_bytes(16))


def format_for(fmt="img", partitioned=False) -> DiskImageFormat:
    """Диспетчер по строке формата: "img"/"raw" (голый том; partitioned=True —
    с MBR), "img-mbr"/"mbr", "vhd". Регистр и ведущая точка не важны (".VHD")."""
    f = str(fmt).lower().lstrip(".")
    if f in ("img", "raw"):
        return RawImage(partitioned=partitioned)
    if f in ("img-mbr", "mbr", "raw-mbr"):
        return RawImage(partitioned=True)
    if f == "vhd":
        return VhdImage()
    raise ValueError("unknown image format: %r (use 'img', 'img-mbr' or 'vhd')" % (fmt,))


# ---------------------------------------------------------------- импорт (автодетект)

def _looks_like_fat32(blob) -> bool:
    return len(blob) >= 90 and blob[82:90] == b"FAT32   "


def extract_volume(blob: bytes) -> bytes:
    """Автодетект формата и извлечение сырого FAT32-тома. VHD -> снять футер (и вглубь);
    голый том -> как есть; MBR -> вырезать раздел. ISO/прочее -> ошибка."""
    blob = bytes(blob)
    # 1) VHD? (футер в последних 512Б)
    if len(blob) >= 512 and _vhd_footer_valid(blob[-512:]):
        return extract_volume(blob[:-512])          # внутри — partitioned или голый
    # 2) голый FAT32-том? (FSType "FAT32   " в BPB@82)
    if _looks_like_fat32(blob):
        vol = bytearray(blob)
        _fix_hiddsec(vol, 0)                        # отдельный том -> 0 скрытых секторов
        return bytes(vol)
    # 3) MBR-раздел?
    part = _parse_mbr_partition(blob)
    if part:
        start, secs = part
        vol = bytearray(blob[start * SECTOR: start * SECTOR + secs * SECTOR])
        if _looks_like_fat32(vol):
            _fix_hiddsec(vol, 0)
            return bytes(vol)
    raise ValueError("image is not recognized as FAT32 (.img / .img+MBR / .vhd); "
                     "ISO 9660 is not supported")
