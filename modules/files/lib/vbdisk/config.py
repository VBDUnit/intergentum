# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Конфигурация диска.

Этап 1: минимальный набор, но форма стабильна — поля шифрования/целостности/
вегетативки добавятся на своих этапах, ломать существующие не придётся.
"""

from dataclasses import dataclass, field
from typing import Optional

from . import layout


def check_timeout(timeout) -> float:
    """Таймаут замка обязан быть конечным положительным числом (ожиданий без
    предела в либе нет). Возвращает его как float."""
    if timeout is None or isinstance(timeout, bool):
        raise ValueError("lock timeout must be a finite positive number, got %r" % (timeout,))
    t = float(timeout)
    if not (t > 0.0) or t != t or t == float("inf"):
        raise ValueError("lock timeout must be a finite positive number, got %r" % (timeout,))
    return t


def check_batch_bytes(n) -> int:
    """Шаг батча длинной операции: целое > 0 (округляется вверх до кластера)."""
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError("batch size must be a positive int (bytes), got %r" % (n,))
    return n


def check_retries(n) -> int:
    """Число перезапусков длинной операции в режиме без копии: целое >= 0."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("retries must be an int >= 0, got %r" % (n,))
    return n


@dataclass
class DiskConfig:
    """Параметры одного виртуального диска.

    size_bytes  — запрошенный размер ТОМА (без control-области). Выравнивается
                  вверх по сектору при создании.
    name        — имя диска (= имя сегмента в двери хоста). None → либа сама
                  сделает уникальное из случайных байтов двери. Служебные имена
                  (замки) выводятся из него: "<name>.meta", "<name>.stripe<i>".
    lock_timeout — конечный таймаут ожидания любого замка, секунды (по умолчанию 30).
                  «Ждать вечно» не бывает: истёк срок -> LockError.
    cluster_size, sector_size — геометрия FAT32 (используется на Этапе 2).
    mlock       — лочить ли память от свопа (дефолт ON, см. §11/§18). Если ОС не
                  поддерживает и mlock запрошен явно → ошибка; иначе мягкий откат.
    require_ram — проверять ли доступность физической RAM перед созданием (§18).
    label, serial — метка тома и серийный номер (Этап 2, метаданные FAT).
    """
    size_bytes: int
    name: Optional[str] = None
    cluster_size: int = 4096
    sector_size: int = layout.SECTOR_SIZE
    mlock: bool = True
    mlock_strict: bool = False
    require_ram: bool = True
    encryption: str = "shake256"   # живое шифрование диска: off/xor/shake256/chacha20/aes256
    integrity: str = "crc"         # целостность живого кластера: off/crc/mac(уровень 3)
    mac_metadata: bool = True      # уровень 2: MAC-чекпоинт метаданных ФС (если есть живой ключ)
    striped_locks: bool = False    # Фаза B: полосатые локи данных (параллелизм разных файлов)
    # Происхождение живого ключа: "ephemeral" (дефолт, случайный, персистентности нет) /
    # "password" (ключ = scrypt(password, соль); соль не секрет, едет в снапшот) /
    # "external" (ключ 32Б даёт хост). Ключ НИКОГДА не пишется в снапшот/образ.
    key_source: str = "ephemeral"
    password: object = None        # str/bytes для key_source="password"
    external_key: object = None    # 32 байта для key_source="external"
    label: str = "NO NAME"
    serial: Optional[int] = None
    lock_timeout: float = 30.0
    # Длинные операции (export_image, save_dump, check_volume, load_volume): умолчания,
    # каждый вызов может перекрыть. bulk_copy=True — срез под замком, потом работа над
    # копией без замка (+1 объём тома в памяти); False — без копии: батчи под замком,
    # между батчами сверка поколения, при изменении тома — перезапуск (bulk_retries
    # раз, 0 = сразу ошибка VolumeChanged). bulk_batch_bytes — шаг батча и прогресса.
    bulk_copy: bool = True
    bulk_batch_bytes: int = 100 * 1024 * 1024
    bulk_retries: int = 2

    def __post_init__(self):
        if self.size_bytes <= 0:
            raise ValueError("size_bytes must be > 0")
        if self.sector_size != 512:
            # На Этапе 1 держим 512; иные секторы — позже, аккуратно.
            raise ValueError("only sector_size=512 is supported")
        if self.cluster_size % self.sector_size != 0:
            raise ValueError("cluster_size must be a multiple of sector_size")
        check_timeout(self.lock_timeout)
        check_batch_bytes(self.bulk_batch_bytes)
        check_retries(self.bulk_retries)
        # выравнивание размера тома вверх по сектору
        rem = self.size_bytes % self.sector_size
        if rem:
            self.size_bytes += self.sector_size - rem

    @property
    def total_shm_size(self) -> int:
        """Размер сегмента без meta-региона = control-область + том (справочно)."""
        return layout.CONTROL_SIZE + self.size_bytes
