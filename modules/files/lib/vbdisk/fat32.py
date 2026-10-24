# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Ядро FAT32: геометрия, форматирование, парсинг с валидацией, доступ к таблице
FAT и операции с цепочками кластеров.

Пишем «флешечный» FAT32 (корректные BPB/FSInfo/бэкап-бут/2×FAT/цепочки), без
упора в минимум 65525 кластеров. Валидация BPB на чтении ловит порчу/атаки уровня
runZero (например BPB_FATSz32=0x80000001 → регионы не влезают в том → отказ).

Защита цепочек от петель — структурным инвариантом (длина цепочки не может
превышать число кластеров), а не произвольным лимитом; на Этапе 7 сверху ляжет
серотонин вегетативки. Явного visited-set как основной защиты нет (§15).
"""

import struct
from dataclasses import dataclass

from . import fatconst as C
from .errors import FSCorruptionError, DiskFullError


# =====================================================================
#  Геометрия
# =====================================================================

@dataclass(frozen=True)
class Geometry:
    bytes_per_sector: int
    sectors_per_cluster: int
    reserved_sectors: int
    num_fats: int
    fat_size_sectors: int          # BPB_FATSz32
    total_sectors: int             # BPB_TotSec32
    count_of_clusters: int         # число КЛАСТЕРОВ ДАННЫХ (не считая 0,1)
    root_cluster: int

    @property
    def cluster_size(self) -> int:
        return self.sectors_per_cluster * self.bytes_per_sector

    @property
    def first_data_sector(self) -> int:
        return self.reserved_sectors + self.num_fats * self.fat_size_sectors

    @property
    def max_valid_cluster(self) -> int:
        # номера кластеров данных: 2 .. count_of_clusters+1
        return self.count_of_clusters + 1

    def fat_entry_offset(self, cluster: int, fat_index: int = 0) -> int:
        """Смещение (в байтах от начала тома) записи FAT для кластера."""
        fat_start = (self.reserved_sectors
                     + fat_index * self.fat_size_sectors) * self.bytes_per_sector
        return fat_start + cluster * 4

    def cluster_offset(self, cluster: int) -> int:
        """Смещение (в байтах от начала тома) данных кластера."""
        return (self.first_data_sector * self.bytes_per_sector
                + (cluster - 2) * self.cluster_size)


def compute_geometry(volume_size: int, cluster_size: int, sector_size: int = 512) -> Geometry:
    """Рассчитать геометрию FAT32 по размеру тома. Формула FATSz — из fatgen103."""
    bps = sector_size
    if cluster_size % bps != 0:
        raise ValueError("cluster_size is not a multiple of sector_size")
    spc = cluster_size // bps
    if spc not in (1, 2, 4, 8, 16, 32, 64, 128):
        raise ValueError("sectors_per_cluster must be a power of two in 1..128")

    total_sectors = volume_size // bps
    reserved = C.RESERVED_SECTORS_FAT32
    num_fats = C.NUM_FATS

    # Формула Microsoft (fatgen103), FAT32, RootDirSectors=0:
    tmpval1 = total_sectors - reserved
    tmpval2 = (256 * spc + num_fats) // 2
    if tmpval1 <= 0 or tmpval2 <= 0:
        raise ValueError("volume is too small for FAT32")
    fat_size = (tmpval1 + (tmpval2 - 1)) // tmpval2

    data_sectors = total_sectors - (reserved + num_fats * fat_size)
    if data_sectors <= 0:
        raise ValueError("volume is too small: no sectors left for data")
    count_of_clusters = data_sectors // spc
    if count_of_clusters < 1:
        raise ValueError("volume is too small: not a single data cluster")

    return Geometry(
        bytes_per_sector=bps,
        sectors_per_cluster=spc,
        reserved_sectors=reserved,
        num_fats=num_fats,
        fat_size_sectors=fat_size,
        total_sectors=total_sectors,
        count_of_clusters=count_of_clusters,
        root_cluster=C.ROOT_CLUSTER,
    )


def _validate_geometry(geom: Geometry, buffer_size: int) -> None:
    """Проверить, что геометрия непротиворечива и все регионы влезают в том.
    Ловит порчу/атаки (runZero-переполнение и т.п.). Кидает FSCorruptionError."""
    g = geom
    if g.bytes_per_sector not in (512, 1024, 2048, 4096):
        raise FSCorruptionError("BPB: invalid bytes_per_sector=%d" % g.bytes_per_sector)
    if g.sectors_per_cluster not in (1, 2, 4, 8, 16, 32, 64, 128):
        raise FSCorruptionError("BPB: invalid sectors_per_cluster=%d" % g.sectors_per_cluster)
    if g.num_fats < 1:
        raise FSCorruptionError("BPB: num_fats<1")
    if g.reserved_sectors < 1:
        raise FSCorruptionError("BPB: reserved_sectors<1")
    if g.fat_size_sectors < 1:
        raise FSCorruptionError("BPB: fat_size_sectors<1")
    if g.total_sectors < 1:
        raise FSCorruptionError("BPB: total_sectors<1")

    # том должен влезать в наш буфер
    if g.total_sectors * g.bytes_per_sector > buffer_size:
        raise FSCorruptionError(
            "BPB: volume (%d sectors) is larger than the buffer (%d bytes)"
            % (g.total_sectors, buffer_size))

    # РЕГИОН FAT + reserved не должен вылезать за том — здесь ловится FATSz32=0x80000001
    meta_sectors = g.reserved_sectors + g.num_fats * g.fat_size_sectors
    if meta_sectors >= g.total_sectors:
        raise FSCorruptionError(
            "BPB: reserved+FAT (%d sectors) >= total (%d): data region is empty/invalid"
            % (meta_sectors, g.total_sectors))

    data_sectors = g.total_sectors - meta_sectors
    coc = data_sectors // g.sectors_per_cluster
    if coc < 1:
        raise FSCorruptionError("BPB: no data clusters")
    if coc != g.count_of_clusters:
        raise FSCorruptionError(
            "BPB: count_of_clusters (%d) disagrees with the recomputed value (%d)"
            % (g.count_of_clusters, coc))

    # FAT должна вмещать записи всех кластеров + 2 служебных
    need = (g.count_of_clusters + 2) * 4
    have = g.fat_size_sectors * g.bytes_per_sector
    if have < need:
        raise FSCorruptionError(
            "BPB: FAT is too small (%d bytes) for %d clusters (%d bytes needed)"
            % (have, g.count_of_clusters, need))

    if not (2 <= g.root_cluster <= g.max_valid_cluster):
        raise FSCorruptionError("BPB: root_cluster=%d is out of range" % g.root_cluster)


# =====================================================================
#  FAT32-том: формат / открытие / доступ / цепочки
# =====================================================================

class Fat32:
    """Обёртка над буфером тома + геометрия. Все операции — по месту в буфере.

    Синхронизацию (RW-лок) обеспечивает вызывающий (VirtualDisk); Fat32 сам локов
    не берёт. Вегетативка (серотонин на шагах) прикрутится на Этапе 7.
    """

    def __init__(self, vol, geom: Geometry, codec=None):
        self.vol = vol          # writable buffer (memoryview / bytearray)
        self.geom = geom
        self.codec = codec      # ClusterCodec | None (шифрование/целостность кластеров)
        # трекер инкрементальных снапшотов: control-вьюха диска (или None для
        # standalone/валидации). Обновляется под локом метаданных.
        self._ctrl = None

    def _note_gen(self):
        if self._ctrl is not None:
            from . import layout
            layout.bump_gen(self._ctrl)

    def _note_cluster(self, cluster: int):
        if self._ctrl is not None:
            from . import layout
            layout.bump_gen(self._ctrl)
            layout.raise_hiwater(self._ctrl, cluster)

    # --- фабрики ---

    @classmethod
    def format(cls, vol, volume_size: int, cluster_size: int,
               label: str = "NO NAME", serial: int = 0,
               sector_size: int = 512, codec=None, now=None) -> "Fat32":
        """Отформатировать буфер под FAT32 и вернуть готовый Fat32. now — unix-время
        для даты метки тома (None — фиксированная 2024-01-01, как раньше)."""
        geom = compute_geometry(volume_size, cluster_size, sector_size)
        _validate_geometry(geom, len(vol))
        self = cls(vol, geom, codec=codec)
        self._write_format(label, serial, now)
        return self

    @classmethod
    def open(cls, vol, volume_size: int, codec=None) -> "Fat32":
        """Открыть уже отформатированный том: распарсить BPB и провалидировать."""
        geom = cls._parse_bpb(vol, volume_size)
        return cls(vol, geom, codec=codec)

    # --- разбор BPB ---

    @staticmethod
    def _parse_bpb(vol, volume_size: int) -> Geometry:
        bps = struct.unpack_from("<H", vol, C.BPB_BytsPerSec)[0]
        spc = vol[C.BPB_SecPerClus] if bps else 0
        reserved = struct.unpack_from("<H", vol, C.BPB_RsvdSecCnt)[0]
        num_fats = vol[C.BPB_NumFATs]
        fat_size = struct.unpack_from("<I", vol, C.BPB_FATSz32)[0]
        total_sectors = struct.unpack_from("<I", vol, C.BPB_TotSec32)[0]
        root_cluster = struct.unpack_from("<I", vol, C.BPB_RootClus)[0]
        signature = struct.unpack_from("<H", vol, 510)[0]

        if signature != C.BOOT_SIGNATURE:
            raise FSCorruptionError("boot sector has no 0xAA55 signature")
        if bps == 0 or spc == 0:
            raise FSCorruptionError("BPB: zero bytes_per_sector/sectors_per_cluster")

        # предварительно считаем count_of_clusters из «сырых» полей
        meta = reserved + num_fats * fat_size
        if meta >= total_sectors:
            # ловим runZero-переполнение ДО арифметики с огромными числами
            raise FSCorruptionError(
                "BPB: reserved+FAT (%d) >= total (%d): damaged or hostile" % (meta, total_sectors))
        coc = (total_sectors - meta) // spc

        geom = Geometry(
            bytes_per_sector=bps,
            sectors_per_cluster=spc,
            reserved_sectors=reserved,
            num_fats=num_fats,
            fat_size_sectors=fat_size,
            total_sectors=total_sectors,
            count_of_clusters=coc,
            root_cluster=root_cluster,
        )
        _validate_geometry(geom, volume_size)
        return geom

    # --- запись формата ---

    def _write_format(self, label: str, serial: int, now=None) -> None:
        g = self.geom
        vol = self.vol
        bps = g.bytes_per_sector

        # 1) обнулить служебную зону: reserved + обе FAT (данные не трогаем — буфер
        #    и так нулевой; корень обнулим точечно)
        end_meta = g.first_data_sector * bps
        vol[0:end_meta] = b"\x00" * end_meta

        # 2) загрузочный сектор (BPB)
        boot = bytearray(bps)
        boot[C.BS_jmpBoot:C.BS_jmpBoot + 3] = b"\xEB\x58\x90"
        boot[C.BS_OEMName:C.BS_OEMName + 8] = b"MSWIN4.1"
        struct.pack_into("<H", boot, C.BPB_BytsPerSec, bps)
        boot[C.BPB_SecPerClus] = g.sectors_per_cluster
        struct.pack_into("<H", boot, C.BPB_RsvdSecCnt, g.reserved_sectors)
        boot[C.BPB_NumFATs] = g.num_fats
        struct.pack_into("<H", boot, C.BPB_RootEntCnt, 0)
        struct.pack_into("<H", boot, C.BPB_TotSec16, 0)
        boot[C.BPB_Media] = C.MEDIA_FIXED
        struct.pack_into("<H", boot, C.BPB_FATSz16, 0)
        struct.pack_into("<H", boot, C.BPB_SecPerTrk, 63)
        struct.pack_into("<H", boot, C.BPB_NumHeads, 255)
        struct.pack_into("<I", boot, C.BPB_HiddSec, 0)
        struct.pack_into("<I", boot, C.BPB_TotSec32, g.total_sectors)
        struct.pack_into("<I", boot, C.BPB_FATSz32, g.fat_size_sectors)
        struct.pack_into("<H", boot, C.BPB_ExtFlags, 0)     # 0 = FAT'ы зеркалируются
        struct.pack_into("<H", boot, C.BPB_FSVer, 0)
        struct.pack_into("<I", boot, C.BPB_RootClus, g.root_cluster)
        struct.pack_into("<H", boot, C.BPB_FSInfo, C.FSINFO_SECTOR)
        struct.pack_into("<H", boot, C.BPB_BkBootSec, C.BACKUP_BOOT_SECTOR)
        boot[C.BS_DrvNum] = 0x80
        boot[C.BS_BootSig] = C.EXT_BOOT_SIG
        struct.pack_into("<I", boot, C.BS_VolID, serial & 0xFFFFFFFF)
        lab = (label.encode("ascii", "replace")[:11]).ljust(11, b" ")
        boot[C.BS_VolLab:C.BS_VolLab + 11] = lab
        boot[C.BS_FilSysType:C.BS_FilSysType + 8] = b"FAT32   "
        struct.pack_into("<H", boot, 510, C.BOOT_SIGNATURE)
        vol[0:bps] = boot

        # 3) FSInfo (сектор 1)
        self._write_fsinfo_sector(C.FSINFO_SECTOR)

        # 4) бэкап-бут (сектор 6): копии 0,1,2 -> 6,7,8
        bk = C.BACKUP_BOOT_SECTOR
        vol[bk * bps:(bk + 1) * bps] = vol[0:bps]
        vol[(bk + 1) * bps:(bk + 2) * bps] = vol[1 * bps:2 * bps]
        # сектор 2 нулевой — копия тоже нулевая (уже обнулено)

        # 5) инициализация FAT: [0],[1] служебные; корень (кластер 2) = EOC
        self._raw_set_all_fats(0, C.FAT0_VALUE)
        self._raw_set_all_fats(1, C.FAT1_VALUE)
        for c in range(2, g.root_cluster):
            self._raw_set_all_fats(c, C.FAT_FREE)
        self._raw_set_all_fats(g.root_cluster, C.EOC)

        # 6) корень: собрать блок с записью-меткой тома и записать ЧЕРЕЗ write_cluster
        #    (если есть кодек — кластер зашифруется и получит tag)
        root_block = bytearray(g.cluster_size)
        root_block[0:C.DIR_ENTRY_SIZE] = self._build_volume_label_entry(label, now)
        self.write_cluster(g.root_cluster, root_block)

        # 7) FSInfo: свободно = все кластеры минус корневой; hint = следующий
        free = g.count_of_clusters - (g.root_cluster - 2 + 1)
        self.write_fsinfo(free_count=free, next_free=g.root_cluster + 1)

    def _build_volume_label_entry(self, label: str, now=None) -> bytes:
        """Собрать директорную запись-метку тома (ATTR_VOLUME_ID). Имя = метка,
        11 байт с пробелами; кластер/размер = 0; дата = now (или 2024-01-01)."""
        from . import dirent as D
        lab = (label.encode("ascii", "replace")[:11]).ljust(11, b" ")
        entry = bytearray(C.DIR_ENTRY_SIZE)
        entry[0:11] = lab
        entry[11] = C.ATTR_VOLUME_ID
        if now is None:
            fat_date, fat_time = ((2024 - 1980) << 9) | (1 << 5) | 1, 0
        else:
            fat_date, fat_time, _tenth = D.fat_stamp_from_unix(now)
        struct.pack_into("<H", entry, 14, fat_time)   # CrtTime
        struct.pack_into("<H", entry, 16, fat_date)   # CrtDate
        struct.pack_into("<H", entry, 18, fat_date)   # LstAccDate
        struct.pack_into("<H", entry, 22, fat_time)   # WrtTime
        struct.pack_into("<H", entry, 24, fat_date)   # WrtDate
        return bytes(entry)

    def _write_fsinfo_sector(self, sector: int) -> None:
        bps = self.geom.bytes_per_sector
        off = sector * bps
        fsi = bytearray(bps)
        struct.pack_into("<I", fsi, C.FSI_LeadSig, C.FSINFO_LEAD_SIG)
        struct.pack_into("<I", fsi, C.FSI_StrucSig, C.FSINFO_STRUC_SIG)
        struct.pack_into("<I", fsi, C.FSI_Free_Count, 0xFFFFFFFF)
        struct.pack_into("<I", fsi, C.FSI_Nxt_Free, C.FSINFO_NO_HINT)
        struct.pack_into("<I", fsi, C.FSI_TrailSig, C.FSINFO_TRAIL_SIG)
        self.vol[off:off + bps] = fsi

    # --- FSInfo чтение/запись ---

    def read_fsinfo(self):
        """(free_count, next_free). Значения могут быть 'неизвестно' (0xFFFFFFFF)."""
        bps = self.geom.bytes_per_sector
        off = C.FSINFO_SECTOR * bps
        lead = struct.unpack_from("<I", self.vol, off + C.FSI_LeadSig)[0]
        trail = struct.unpack_from("<I", self.vol, off + C.FSI_TrailSig)[0]
        if lead != C.FSINFO_LEAD_SIG or trail != C.FSINFO_TRAIL_SIG:
            raise FSCorruptionError("FSInfo: bad signatures")
        free = struct.unpack_from("<I", self.vol, off + C.FSI_Free_Count)[0]
        nxt = struct.unpack_from("<I", self.vol, off + C.FSI_Nxt_Free)[0]
        return free, nxt

    def write_fsinfo(self, free_count: int, next_free: int) -> None:
        bps = self.geom.bytes_per_sector
        off = C.FSINFO_SECTOR * bps
        # если сектор ещё не инициализирован — инициализируем
        lead = struct.unpack_from("<I", self.vol, off + C.FSI_LeadSig)[0]
        if lead != C.FSINFO_LEAD_SIG:
            self._write_fsinfo_sector(C.FSINFO_SECTOR)
        struct.pack_into("<I", self.vol, off + C.FSI_Free_Count, free_count & 0xFFFFFFFF)
        struct.pack_into("<I", self.vol, off + C.FSI_Nxt_Free, next_free & 0xFFFFFFFF)
        # зеркалим FSInfo в бэкап (сектор 7)
        bk_off = (C.BACKUP_BOOT_SECTOR + 1) * bps
        self.vol[bk_off:bk_off + bps] = self.vol[off:off + bps]
        self._note_gen()

    # --- доступ к FAT ---

    def _check_cluster(self, cluster: int) -> None:
        if not (0 <= cluster <= self.geom.max_valid_cluster):
            raise FSCorruptionError("cluster number %d is outside [0,%d]"
                                    % (cluster, self.geom.max_valid_cluster))

    def get_fat(self, cluster: int) -> int:
        """Значение записи FAT (28 бит) для кластера (из копии #0)."""
        self._check_cluster(cluster)
        raw = struct.unpack_from("<I", self.vol, self.geom.fat_entry_offset(cluster, 0))[0]
        return raw & C.FAT32_MASK

    def set_fat(self, cluster: int, value: int) -> None:
        """Записать значение (28 бит) во ВСЕ копии FAT, сохраняя старшие 4 бита."""
        self._check_cluster(cluster)
        for fi in range(self.geom.num_fats):
            off = self.geom.fat_entry_offset(cluster, fi)
            old = struct.unpack_from("<I", self.vol, off)[0]
            new = (old & 0xF0000000) | (value & C.FAT32_MASK)
            struct.pack_into("<I", self.vol, off, new)
        self._note_cluster(cluster)   # выделение/освобождение -> hiwater покрывает кластер

    def _raw_set_all_fats(self, cluster: int, raw_value: int) -> None:
        """Записать полные 32 бита во все копии (для служебных FAT[0]/FAT[1])."""
        for fi in range(self.geom.num_fats):
            off = self.geom.fat_entry_offset(cluster, fi)
            struct.pack_into("<I", self.vol, off, raw_value & 0xFFFFFFFF)

    @staticmethod
    def is_eoc(value: int) -> bool:
        return (value & C.FAT32_MASK) >= C.EOC_MIN

    @staticmethod
    def is_free(value: int) -> bool:
        return (value & C.FAT32_MASK) == C.FAT_FREE

    # --- цепочки кластеров ---

    def follow_chain(self, start: int):
        """Генератор номеров кластеров цепочки от start до EOC.

        Петли/пересечения ловятся структурным инвариантом: длина валидной цепочки
        не может превышать число кластеров. Превышение → FSCorruptionError. Это не
        произвольный лимит, а инвариант формата (на Этапе 7 добавится серотонин)."""
        g = self.geom
        limit = g.count_of_clusters + 1
        cur = start
        steps = 0
        while True:
            if not (2 <= cur <= g.max_valid_cluster):
                raise FSCorruptionError("cluster chain points to an invalid cluster %d" % cur)
            yield cur
            val = self.get_fat(cur)
            if self.is_eoc(val):
                return
            if self.is_free(val):
                raise FSCorruptionError("broken cluster chain: cluster %d points to a free cluster" % cur)
            steps += 1
            if steps > limit:
                raise FSCorruptionError("loop or cross-link in the cluster chain (from %d)" % start)
            cur = val

    def chain_length(self, start: int) -> int:
        return sum(1 for _ in self.follow_chain(start))

    def alloc_cluster(self) -> int:
        """Выделить один свободный кластер, пометить EOC, обновить FSInfo.
        Кидает DiskFullError, если свободных нет."""
        g = self.geom
        free, nxt = self.read_fsinfo()
        if nxt == C.FSINFO_NO_HINT or not (2 <= nxt <= g.max_valid_cluster):
            nxt = 2
        # круговой поиск свободного кластера начиная с hint
        total = g.count_of_clusters
        cur = nxt
        for _ in range(total):
            if self.is_free(self.get_fat(cur)):
                self.set_fat(cur, C.EOC)
                new_free = (free - 1) if free != 0xFFFFFFFF else 0xFFFFFFFF
                nf = cur + 1 if cur < g.max_valid_cluster else 2
                self.write_fsinfo(new_free, nf)
                return cur
            cur = cur + 1 if cur < g.max_valid_cluster else 2
        raise DiskFullError("no free clusters left on the volume")

    def alloc_chain(self, count: int) -> int:
        """Выделить цепочку из count кластеров, связать, вернуть первый кластер.
        При нехватке — откатывает уже выделенное и кидает DiskFullError."""
        if count < 1:
            raise ValueError("count>=1")
        allocated = []
        try:
            for _ in range(count):
                allocated.append(self.alloc_cluster())
        except DiskFullError:
            for c in allocated:
                self.set_fat(c, C.FAT_FREE)
            self._return_free(len(allocated))
            raise
        # связать: alloc_cluster пометил каждый EOC; перепишем связи
        for i in range(len(allocated) - 1):
            self.set_fat(allocated[i], allocated[i + 1])
        # последний остаётся EOC
        return allocated[0]

    def free_chain(self, start: int) -> int:
        """Освободить всю цепочку от start. Возвращает число освобождённых."""
        clusters = list(self.follow_chain(start))
        for c in clusters:
            self.set_fat(c, C.FAT_FREE)
        self._return_free(len(clusters), lowest=min(clusters) if clusters else None)
        return len(clusters)

    def _return_free(self, n: int, lowest=None) -> None:
        """Вернуть n кластеров в счётчик FSInfo и подвинуть hint к наименьшему."""
        if n <= 0:
            return
        free, nxt = self.read_fsinfo()
        if free != 0xFFFFFFFF:
            free = free + n
        if lowest is not None:
            if nxt == C.FSINFO_NO_HINT or lowest < nxt:
                nxt = lowest
        self.write_fsinfo(free, nxt)

    def count_free_clusters(self) -> int:
        """Пересчитать свободные кластеры прямым проходом по FAT (для сверки)."""
        g = self.geom
        n = 0
        for c in range(2, g.max_valid_cluster + 1):
            if self.is_free(self.get_fat(c)):
                n += 1
        return n

    # --- чтение/запись данных кластеров ---

    def read_cluster(self, cluster: int) -> bytes:
        self._check_cluster(cluster)
        if cluster < 2:
            raise FSCorruptionError("read_cluster: reserved cluster %d" % cluster)
        off = self.geom.cluster_offset(cluster)
        raw = bytes(self.vol[off:off + self.geom.cluster_size])
        if self.codec is not None:
            return self.codec.decode(cluster, raw)
        return raw

    def write_cluster(self, cluster: int, data, note_gen: bool = True) -> None:
        """note_gen=False — для записи данных в ТОЛЬКО ЧТО выделенную цепочку: её
        выделение (set_fat под локом метаданных) уже подняло поколение, а фаза
        данных в Фазе B идёт без лока метаданных — бамп оттуда был бы гонкой
        чтения-изменения-записи счётчика (на сборке без GIL)."""
        self._check_cluster(cluster)
        if cluster < 2:
            raise FSCorruptionError("write_cluster: reserved cluster %d" % cluster)
        cs = self.geom.cluster_size
        if len(data) > cs:
            raise ValueError("data (%d bytes) is larger than a cluster (%d)" % (len(data), cs))
        # дополняем до полного кластера (шифруем весь кластер целиком)
        if len(data) < cs:
            data = bytes(data) + b"\x00" * (cs - len(data))
        stored = self.codec.encode(cluster, data) if self.codec is not None else data
        off = self.geom.cluster_offset(cluster)
        self.vol[off:off + cs] = stored
        # правка содержимого кластера директории — под локом метаданных
        if note_gen:
            self._note_gen()

    def zero_cluster(self, cluster: int) -> None:
        self.write_cluster(cluster, b"\x00" * self.geom.cluster_size)
