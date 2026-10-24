# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
DiskManager — реестр виртуальных дисков с opaque-токенами и квотами.

Публичный API ссылается на диски по НЕПРОЗРАЧНОМУ токену (случайный hex из двери),
а не по имени сегмента — сам объект диска держим во внутреннем словаре. Наружу —
только ручка (простые данные) для подключения других процессов.

Квоты — законные ресурсные капы (§21 канона), отдельные от вегетативки:
  - потолки (жёсткие, не поднять): 32 диска, 4 ГиБ на диск;
  - дефолты скромные, от доступной RAM (не уронить слабый хост).

Реестр защищён замком двери (make_thread_lock): менеджер можно звать из разных
потоков. Старт-конфиг: список DiskSpec, которые создаются при инициализации.
"""

from dataclasses import dataclass, field
from typing import Optional, List

from .config import DiskConfig
from .disk import VirtualDisk, VirtualDiskHandle
from .host import get_host
from .errors import QuotaError, OwnershipError

# --- жёсткие потолки (не поднять конфигом) ---
CEIL_DISKS = 32
CEIL_DISK_BYTES = 4 * 1024 ** 3          # 4 ГиБ на диск
_DEFAULT_RAM_FRACTION = 0.5              # доля доступной RAM под все диски по умолчанию
_FALLBACK_TOTAL = 256 * 1024 * 1024     # если RAM определить не удалось
_REGISTRY_TIMEOUT = 30.0                 # реестр держится мгновенно; дольше — баг


@dataclass
class DiskSpec:
    """Описание диска для создания (в т.ч. при старте)."""
    size_bytes: int
    label: str = "NO NAME"
    format: bool = True
    cluster_size: int = 4096
    mlock: bool = True
    serial: int = 0


@dataclass
class ManagerConfig:
    max_disks: Optional[int] = None          # None -> потолок
    max_total_bytes: Optional[int] = None    # None -> доля RAM
    max_disk_bytes: Optional[int] = None     # None -> потолок
    ram_fraction: float = _DEFAULT_RAM_FRACTION
    startup_disks: List[DiskSpec] = field(default_factory=list)


@dataclass
class _Entry:
    disk: VirtualDisk
    size_bytes: int
    label: str


class DiskManager:
    def __init__(self, config: Optional[ManagerConfig] = None):
        self.cfg = config or ManagerConfig()
        self._host = get_host()
        self._reg_lock = self._host.make_thread_lock()
        self._disks = {}          # token -> _Entry (карантинный словарь)
        self._closed = False

        # --- разрешение лимитов (дефолты от RAM, всё под потолками) ---
        avail = self._host.ram_available()
        self.max_total_bytes = self.cfg.max_total_bytes or \
            int((avail or _FALLBACK_TOTAL) * self.cfg.ram_fraction)
        self.max_disks = min(self.cfg.max_disks or CEIL_DISKS, CEIL_DISKS)
        self.max_disk_bytes = min(self.cfg.max_disk_bytes or CEIL_DISK_BYTES, CEIL_DISK_BYTES)

        # --- создать диски при старте ---
        for spec in self.cfg.startup_disks:
            self.create_disk(
                spec.size_bytes, label=spec.label, do_format=spec.format,
                cluster_size=spec.cluster_size, mlock=spec.mlock, serial=spec.serial)

    # ------------------------------------------------------------------
    #  Внутреннее: реестр под замком
    # ------------------------------------------------------------------

    def _locked(self, fn):
        self._reg_lock.acquire(_REGISTRY_TIMEOUT)
        try:
            return fn()
        finally:
            self._reg_lock.release()

    def _check_open(self):
        if self._closed:
            raise RuntimeError("DiskManager is closed")

    def _total_allocated(self) -> int:
        return sum(e.size_bytes for e in self._disks.values())

    def _check_quota(self, size_bytes):
        """Под замком реестра."""
        if len(self._disks) >= self.max_disks:
            raise QuotaError("disk count limit reached (%d)" % self.max_disks)
        if size_bytes > self.max_disk_bytes:
            raise QuotaError("disk size %d exceeds the per-disk limit %d"
                             % (size_bytes, self.max_disk_bytes))
        if self._total_allocated() + size_bytes > self.max_total_bytes:
            raise QuotaError("total size limit exceeded: %d + %d > %d"
                             % (self._total_allocated(), size_bytes, self.max_total_bytes))

    def _reserve(self, size_bytes, label):
        """Проверить квоты и занять место в реестре ДО создания диска (чтобы
        параллельные create не проскочили квоту вдвоём). -> токен."""
        def op():
            self._check_open()
            self._check_quota(size_bytes)
            while True:
                t = self._host.random_bytes(8).hex()
                if t not in self._disks:
                    break
            self._disks[t] = _Entry(disk=None, size_bytes=size_bytes, label=label)
            return t
        return self._locked(op)

    def _commit(self, token, disk):
        def op():
            e = self._disks[token]
            e.disk = disk
            e.size_bytes = disk._volume_size
        self._locked(op)

    def _unreserve(self, token):
        self._locked(lambda: self._disks.pop(token, None))

    def _register(self, size_bytes, label, make):
        """Зарезервировать квоту, создать диск через make(), зарегистрировать."""
        token = self._reserve(size_bytes, label)
        try:
            disk = make()
        except BaseException:
            self._unreserve(token)
            raise
        self._commit(token, disk)
        return token

    def _entry(self, token: str) -> _Entry:
        def op():
            self._check_open()
            e = self._disks.get(token)
            if e is None or e.disk is None:
                raise KeyError("no disk with token %r" % token)
            return e
        return self._locked(op)

    # ------------------------------------------------------------------
    #  Публичное
    # ------------------------------------------------------------------

    def create_disk(self, size_bytes: int, label: str = "NO NAME",
                    do_format: bool = True, cluster_size: int = 4096,
                    mlock: bool = True, serial: int = 0,
                    encryption: str = "shake256", integrity: str = "crc",
                    striped_locks: bool = False, key_source: str = "ephemeral",
                    password=None, external_key=None, name=None,
                    lock_timeout=None) -> str:
        """Создать диск, вернуть opaque-токен. Проверяет квоты (число/размер/сумма)."""
        kw = {}
        if lock_timeout is not None:
            kw["lock_timeout"] = lock_timeout
        cfg = DiskConfig(size_bytes=size_bytes, label=label, name=name,
                         cluster_size=cluster_size, mlock=mlock, serial=serial,
                         encryption=encryption, integrity=integrity,
                         striped_locks=striped_locks, key_source=key_source,
                         password=password, external_key=external_key, **kw)

        def make():
            disk = VirtualDisk.create(cfg)
            try:
                if do_format:
                    disk.format_fs(cluster_size=cluster_size, label=label, serial=serial)
            except BaseException:
                disk.destroy()
                raise
            return disk
        return self._register(cfg.size_bytes, label, make)

    def fs(self, token: str):
        """Файловый API диска по токену (под RW-локом / полосами)."""
        return self._entry(token).disk.fs

    def disk(self, token: str) -> VirtualDisk:
        """Сам объект диска (для check_volume/export_key/info и т.п.)."""
        return self._entry(token).disk

    def save_dump(self, token: str, *, master_key=None, password=None,
                  compress=True, cipher="shake256", **bulk) -> bytes:
        """Сохранить диск в дамп-байты. bulk — progress/copy/batch_bytes/retries
        (см. VirtualDisk.export_image)."""
        return self._entry(token).disk.save_dump(
            master_key=master_key, password=password, compress=compress, cipher=cipher,
            **bulk)

    def snapshot(self, token: str) -> bytes:
        """Сырой снапшот диска (быстрая персистентность) — байты."""
        return self._entry(token).disk.snapshot()

    def capture_context(self, token: str, keyframe_interval=10, compress_i=True,
                        compress_p=False):
        """Контекст инкрементального захвата для диска."""
        return self._entry(token).disk.capture_context(
            keyframe_interval=keyframe_interval, compress_i=compress_i,
            compress_p=compress_p)

    def export_image(self, token: str, *, fmt="img", partitioned=False,
                     decrypt=True, **bulk) -> bytearray:
        """Диск как байты образа (.img / .img+MBR / .vhd). bulk — progress/copy/
        batch_bytes/retries (см. VirtualDisk.export_image)."""
        return self._entry(token).disk.export_image(
            fmt=fmt, partitioned=partitioned, decrypt=decrypt, **bulk)

    def check_volume(self, token: str, deep=True, **bulk) -> dict:
        """Проверить том диска (см. VirtualDisk.check_volume)."""
        return self._entry(token).disk.check_volume(deep=deep, **bulk)

    def import_image(self, data, *, mlock=True, encryption="shake256",
                     integrity="crc", validate=True, label="IMPORTED", progress=None,
                     batch_bytes=None) -> str:
        """Новый диск из байтов образа, вернуть токен (с валидацией)."""
        from . import imgexport
        if isinstance(data, str):
            raise TypeError("import_image takes bytes; reading files is the host's job")
        vol = imgexport.extract_volume(bytes(data))
        return self._register(len(vol), label, lambda: VirtualDisk.import_image(
            vol, mlock=mlock, encryption=encryption, integrity=integrity,
            validate=validate, progress=progress, batch_bytes=batch_bytes))

    def restore_from_snapshot(self, blob, *, password=None, key=None, mlock=True,
                              label="RESTORED", validate=True) -> str:
        """Восстановить диск из байтов снапшота и зарегистрировать под токеном.
        Секрет (password=/key=) приносит хозяин; ключа в снапшоте нет."""
        from . import snapshot as _snap
        if isinstance(blob, str):
            raise TypeError("restore_from_snapshot takes bytes; reading files is the "
                            "host's job")
        blob = bytes(blob)
        hdr = _snap.parse_header(blob)
        return self._register(hdr["vol_size"], label, lambda: VirtualDisk.restore_from_snapshot(
            blob, password=password, key=key, mlock=mlock, validate=validate))

    def create_from_dump(self, dump_bytes, *, master_key=None, password=None,
                         label="RESTORED", mlock=True, validate=True,
                         progress=None, batch_bytes=None) -> str:
        """Создать диск из дампа: проверить/расшифровать/распаковать (кортизол на
        распаковке) -> провалидировать структуру под бюджетом (враждебный парсер:
        кольца/бездны выгорают ДО создания диска) -> залить в новый диск."""
        from . import dump as _dump
        from .fat32 import Fat32
        vol_size = _dump.peek_volume_size(dump_bytes)

        def make():
            volume = _dump.load_dump(dump_bytes, master_key=master_key, password=password)
            # cluster_size из BPB образа — чтобы meta-регион совпал по геометрии
            geom = Fat32._parse_bpb(volume, len(volume))
            # --- враждебный парсер (§13): обход структуры под бюджетом ДО ресурсов ---
            if validate:
                from .fs import validate_tree
                from . import vegetative
                tmp = Fat32.open(bytearray(volume), len(volume))   # открытый образ
                validate_tree(tmp, vegetative.Budget(vegetative.disk_limits()))
            cfg = DiskConfig(size_bytes=vol_size, label=label, mlock=mlock,
                             cluster_size=geom.cluster_size)
            disk = VirtualDisk.create(cfg)
            try:
                disk.load_volume(volume, progress=progress, batch_bytes=batch_bytes)
            except BaseException:
                disk.destroy()
                raise
            return disk
        return self._register(vol_size, label, make)

    def handle(self, token: str) -> VirtualDiskHandle:
        """Ручка (простые данные) для подключения диска из другого процесса."""
        return self._entry(token).disk.handle

    def info(self, token: str) -> dict:
        e = self._entry(token)
        d = e.disk.info()
        d.update({"token": token, "label": e.label, "size_bytes": e.size_bytes,
                  "locked": e.disk.locked, "shm_name": e.disk.name})
        return d

    def list_disks(self) -> list:
        """Список токенов всех дисков."""
        return self._locked(lambda: [t for t, e in self._disks.items()
                                     if e.disk is not None])

    def destroy_disk(self, token: str) -> None:
        """Уничтожить диск (освободить RAM, удалить сегмент)."""
        def op():
            self._check_open()
            e = self._disks.get(token)
            if e is None or e.disk is None:
                raise KeyError("no disk with token %r" % token)
            del self._disks[token]
            return e
        d = self._locked(op).disk
        if not d.is_server:
            # роль владельца передана другому объекту/процессу: удалять не нам
            d.close()
            raise OwnershipError("destroy_disk(%r): ownership was handed over; the disk "
                                 "was closed here but not destroyed" % token)
        d.destroy()

    def stats(self) -> dict:
        def op():
            return {
                "disks": len(self._disks),
                "max_disks": self.max_disks,
                "total_bytes": self._total_allocated(),
                "max_total_bytes": self.max_total_bytes,
                "max_disk_bytes": self.max_disk_bytes,
            }
        return self._locked(op)

    def close_all(self) -> None:
        """Уничтожить все диски и закрыть менеджер. Ошибка уничтожения одного диска
        не мешает уничтожить остальные; первая ошибка поднимается в конце (остальные
        — в цепочке __context__)."""
        def op():
            if self._closed:
                return []
            self._closed = True
            disks = [e.disk for e in self._disks.values() if e.disk is not None]
            self._disks.clear()
            return disks
        _destroy_each(self._locked(op))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close_all()
        return False


def _destroy_each(disks):
    """Уничтожить все диски; try/finally гарантирует попытку для каждого."""
    if not disks:
        return
    try:
        if disks[0].is_server:
            disks[0].destroy()
        else:
            disks[0].close()          # владелец теперь другой — только отцепиться
    finally:
        _destroy_each(disks[1:])
