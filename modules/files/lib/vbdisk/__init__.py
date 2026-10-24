# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
vbdisk — виртуальные RAM-диски на FAT32 (чистый stdlib, без зависимостей).

Разделяемая память + настоящая FAT32 + файловый API + разделение между процессами
+ живое шифрование + вегетативная защита + дампы/снапшоты/I/P-кадры/образы.

Мир (память ОС, замки, время, случайность) — только через дверь хоста (host.py):
vbdisk.set_host(дверь) подставляет свою; без подстановки работает
host_default.DefaultHost на stdlib. Файлы либа не открывает: на входе и выходе
дампов, снапшотов, кадров и образов — байты. Автономные помощники (перенос с
реальной ФС, атомарная запись в файл, фоновый автодамп) — vbdisk.standalone,
его пакет сам не импортирует.
"""

from . import errors
from . import layout
from . import fatconst
from . import crypto
from . import dump
from . import blockcodec
from . import vegetative
from . import snapshot
from . import imgexport
from . import incremental
from . import host
from .host import HostMethods, set_host, get_host, default_host_class
from .errors import (VBDiskError, FSCorruptionError, VegetativeExhaustionError,
                     SerotoninExhausted, CortisolExceeded, QuotaError, DiskFullError,
                     RAMError, MemlockError, CryptoError, MacError, IntegrityError,
                     RegionError, LockError, PreviousWriterDied, VolumeSuspect,
                     OperationCancelled, VolumeChanged, VolumeGone, OwnershipError)
from .incremental import CaptureContext
from .imgexport import RawImage, VhdImage, DiskImageFormat
from .config import DiskConfig
from .disk import VirtualDisk, VirtualDiskHandle
from .fat32 import Fat32, Geometry, compute_geometry
from .fs import FileSystem, LockedFileSystem, validate_tree
from .striped import StripedFileSystem
from .directory import Directory
from .manager import DiskManager, ManagerConfig, DiskSpec
from .session import DiskSession, Creature
from .vegetative import Budget, Limits, disk_limits

__all__ = [
    "DiskConfig", "VirtualDisk", "VirtualDiskHandle",
    "HostMethods", "set_host", "get_host", "default_host_class", "host",
    "Fat32", "Geometry", "compute_geometry",
    "FileSystem", "LockedFileSystem", "StripedFileSystem", "Directory",
    "DiskManager", "ManagerConfig", "DiskSpec",
    "DiskSession", "Creature",
    "vegetative", "Budget", "Limits", "disk_limits", "validate_tree",
    "snapshot", "imgexport", "RawImage", "VhdImage", "DiskImageFormat",
    "incremental", "CaptureContext",
    "errors", "layout", "fatconst", "crypto", "dump", "blockcodec",
    "VBDiskError", "FSCorruptionError", "VegetativeExhaustionError",
    "SerotoninExhausted", "CortisolExceeded", "QuotaError", "DiskFullError",
    "RAMError", "MemlockError", "CryptoError", "MacError", "IntegrityError",
    "RegionError", "LockError", "PreviousWriterDied", "VolumeSuspect",
    "OperationCancelled", "VolumeChanged", "VolumeGone", "OwnershipError",
]

__version__ = "0.14.0"
