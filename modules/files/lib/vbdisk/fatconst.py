# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Константы формата FAT32 (по спецификации Microsoft fatgen103 + практика).

Пишем «флешечный» FAT32: корректные структуры, но БЕЗ упора в минимум 65525
кластеров (наш ридер на число кластеров для определения типа не смотрит).
"""

# --- Границы типов FAT (по числу кластеров, fatgen103) ---
# Держимся ≥16 кластеров от границ (совет MS против off-by-N багов чужого кода).
FAT12_MAX = 4084
FAT16_MAX = 65524
FAT32_MIN = 65525   # «строгий» минимум FAT32; мы его НЕ навязываем

# --- Медиа/сигнатуры ---
MEDIA_FIXED = 0xF8
BOOT_SIGNATURE = 0xAA55           # на смещении 510 загрузочного сектора (LE: 55 AA)
EXT_BOOT_SIG = 0x29               # BS_BootSig — есть VolID/VolLab/FilSysType

FSINFO_LEAD_SIG = 0x41615252      # 'RRaA'
FSINFO_STRUC_SIG = 0x61417272     # 'rrAa'
FSINFO_TRAIL_SIG = 0xAA550000
FSINFO_NO_HINT = 0xFFFFFFFF       # next_free неизвестен → искать с кластера 2

# --- Значения записей FAT32 (28 бит значимых, старшие 4 бита резерв) ---
FAT32_MASK = 0x0FFFFFFF
FAT_FREE = 0x00000000
FAT_BAD = 0x0FFFFFFF7 & FAT32_MASK  # 0x0FFFFFF7
EOC_MIN = 0x0FFFFFF8               # всё >= EOC_MIN — конец цепочки
EOC = 0x0FFFFFFF                   # каноничный маркер конца

# FAT[0] и FAT[1] — служебные:
FAT0_VALUE = 0x0FFFFF00 | MEDIA_FIXED   # media в младшем байте + старшие 1
FAT1_VALUE = 0x0FFFFFFF                  # EOC + биты «чистого размонтирования»
FAT1_CLEAN_SHUTDOWN = 0x08000000         # bit27 (в 28-битном поле): 1 = чисто
FAT1_HARD_ERR = 0x04000000               # bit26: 1 = не было ошибок ввода-вывода

# --- Атрибуты директорных записей (Этап 3, кладём заранее) ---
ATTR_READ_ONLY = 0x01
ATTR_HIDDEN = 0x02
ATTR_SYSTEM = 0x04
ATTR_VOLUME_ID = 0x08
ATTR_DIRECTORY = 0x10
ATTR_ARCHIVE = 0x20
ATTR_LONG_NAME = ATTR_READ_ONLY | ATTR_HIDDEN | ATTR_SYSTEM | ATTR_VOLUME_ID  # 0x0F

# --- Стандартные значения геометрии ---
RESERVED_SECTORS_FAT32 = 32       # BPB_RsvdSecCnt: бут(0)+FSInfo(1)+бэкап(6)+добивка
NUM_FATS = 2
FSINFO_SECTOR = 1
BACKUP_BOOT_SECTOR = 6
ROOT_CLUSTER = 2                  # BPB_RootClus: корень с кластера 2

# --- Смещения полей BPB в загрузочном секторе (FAT32) ---
BS_jmpBoot = 0            # 3
BS_OEMName = 3            # 8
BPB_BytsPerSec = 11       # 2
BPB_SecPerClus = 13       # 1
BPB_RsvdSecCnt = 14       # 2
BPB_NumFATs = 16          # 1
BPB_RootEntCnt = 17       # 2  (FAT32: 0)
BPB_TotSec16 = 19         # 2  (FAT32: 0)
BPB_Media = 21            # 1
BPB_FATSz16 = 22          # 2  (FAT32: 0)
BPB_SecPerTrk = 24        # 2
BPB_NumHeads = 26         # 2
BPB_HiddSec = 28          # 4
BPB_TotSec32 = 32         # 4
BPB_FATSz32 = 36          # 4
BPB_ExtFlags = 40         # 2
BPB_FSVer = 42            # 2
BPB_RootClus = 44         # 4
BPB_FSInfo = 48           # 2
BPB_BkBootSec = 50        # 2
BPB_Reserved = 52         # 12
BS_DrvNum = 64            # 1
BS_Reserved1 = 65         # 1
BS_BootSig = 66           # 1
BS_VolID = 67             # 4
BS_VolLab = 71            # 11
BS_FilSysType = 82        # 8

# --- Смещения полей FSInfo ---
FSI_LeadSig = 0          # 4
FSI_StrucSig = 484       # 4
FSI_Free_Count = 488     # 4
FSI_Nxt_Free = 492       # 4
FSI_TrailSig = 508       # 4

DIR_ENTRY_SIZE = 32      # размер одной директорной записи
