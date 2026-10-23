# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
VirtualDisk — связка «сегмент двери + замки двери + mlock + крипта + FAT32».

Раскладка сегмента: [control][meta][volume] (см. region.py). Живое шифрование и
целостность вшиты через ClusterCodec, который дёргается из
Fat32.read_cluster/write_cluster: шифруются данные и директории, BPB/FAT открыты.

С 0.12.0 либа касается мира только через дверь хоста (host.py):
  - сегмент — host.segment_create/attach по ИМЕНИ диска;
  - замки — host.make_rw_lock по выведенным именам "<имя>.meta", "<имя>.stripe<i>";
  - ожидания — всегда с конечным таймаутом (DiskConfig.lock_timeout);
  - время меток файлов и случайность — через дверь.

Ключ шифрования в разделяемой памяти НЕ хранится (там только его отпечаток для
проверки): каждый процесс держит ключ у себя. Подключение — attach(handle, key=…)
или password=…; владелец отдаёт ключ хозяину через export_key().

Ручка (VirtualDiskHandle) — простые данные: подключиться по ней может и посторонний
процесс (если его дверь умеет находить замки по имени).

«Подозрительный» том: дверь сообщила, что прошлый писатель умер, не отпустив
замок (PreviousWriterDied) -> флаг в control-области (виден всем процессам) ->
проверка структуры и данных -> VolumeSuspect с отчётом. Подробно — check_volume().
"""

import hmac
import struct
from contextlib import contextmanager
from dataclasses import dataclass

from . import layout
from . import crypto
from . import fatconst as C
from . import dump as _dump
from .config import DiskConfig, check_timeout, check_batch_bytes, check_retries
from .region import SharedRegion
from .host import get_host
from .locks import DiskLock, freeze
from .errors import (RAMError, MemlockError, MacError, CryptoError, RegionError,
                     LockError, PreviousWriterDied, VolumeSuspect, FSCorruptionError,
                     IntegrityError, VegetativeExhaustionError, OperationCancelled,
                     VolumeChanged, VolumeGone, OwnershipError)
from .fat32 import Fat32, compute_geometry
from .fs import FileSystem, LockedFileSystem
from .blockcodec import ClusterCodec, INTEGRITY_OFF, INTEGRITY_CRC, INTEGRITY_MAC

_RAM_MARGIN = 0.9

_INTEGRITY_ID = {"off": INTEGRITY_OFF, "crc": INTEGRITY_CRC, "mac": INTEGRITY_MAC}
_INTEGRITY_NAME = {v: k for k, v in _INTEGRITY_ID.items()}
_KS_NAME = {layout.KS_EPHEMERAL: "ephemeral", layout.KS_PASSWORD: "password",
            layout.KS_EXTERNAL: "external"}
_SUSPECT_NAME = {layout.SUSPECT_OK: "ok", layout.SUSPECT_PENDING: "pending",
                 layout.SUSPECT_VERIFIED: "verified", layout.SUSPECT_DAMAGED: "damaged"}

_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")
_NAME_MAX = 64
_REPORT_LIST_CAP = 50          # сколько ошибок/путей держим в отчёте проверки
_BULK_DEFAULTS = {"bulk_copy": True, "bulk_batch_bytes": 100 * 1024 * 1024,
                  "bulk_retries": 2}


def _report_err(rep, msg):
    rep["ok"] = False
    if len(rep["errors"]) < _REPORT_LIST_CAP:
        rep["errors"].append(msg)


def _report_damaged(rep, path, ex):
    _report_err(rep, "file %s: %s: %s" % (path, type(ex).__name__, ex))
    if len(rep["damaged_files"]) < _REPORT_LIST_CAP:
        rep["damaged_files"].append(path)


def _sector_align(n, sec=512):
    return ((n + sec - 1) // sec) * sec


def _check_name(name):
    if not isinstance(name, str) or not name or len(name) > _NAME_MAX \
            or not set(name) <= _NAME_CHARS or name[0] in ".-":
        raise ValueError("disk name must be 1..%d chars of [A-Za-z0-9_.-], not starting "
                         "with '.' or '-', got %r" % (_NAME_MAX, name))
    return name


def meta_lock_name(name):
    """Имя замка метаданных диска."""
    return name + ".meta"


def stripe_lock_name(name, i):
    """Имя замка i-й полосы данных (Фаза B)."""
    return "%s.stripe%d" % (name, i)


def _key_check(master):
    """Отпечаток мастер-ключа для control-области: по нему подключающийся процесс
    узнаёт, что принёс верный ключ. Из отпечатка ключ не восстановить."""
    return crypto.mac(bytes(master), b"vbdisk key check v1", person=b"vbd-kchk",
                      digest_size=layout.KEY_CHECK_SIZE)


# =====================================================================
#  Ручка диска — простые данные
# =====================================================================

_HANDLE_FIELDS = (
    ("name", str), ("total_size", int), ("volume_size", int), ("meta_size", int),
    ("striped", bool), ("n_stripes", int), ("cipher_id", int), ("integrity", int),
    ("lock_timeout", float), ("instance_id", str), ("format_version", int),
    # необязательные (нет в словаре — умолчания): параметры длинных операций
    ("bulk_copy", bool), ("bulk_batch_bytes", int), ("bulk_retries", int),
)


@dataclass(frozen=True)
class VirtualDiskHandle:
    """Всё, что нужно процессу, чтобы подключиться к диску. Только простые значения
    (str/int/bool/float); ключа шифрования здесь НЕТ. Передавать — как удобно хозяину
    (to_dict()/from_dict()). instance_id — случайный идентификатор ЭКЗЕМПЛЯРА диска:
    устаревшая ручка к пересозданному под тем же именем диску не подключится."""
    name: str
    total_size: int
    volume_size: int
    meta_size: int
    striped: bool
    n_stripes: int
    cipher_id: int
    integrity: int
    lock_timeout: float
    instance_id: str
    format_version: int = layout.FORMAT_VERSION
    bulk_copy: bool = _BULK_DEFAULTS["bulk_copy"]
    bulk_batch_bytes: int = _BULK_DEFAULTS["bulk_batch_bytes"]
    bulk_retries: int = _BULK_DEFAULTS["bulk_retries"]

    def to_dict(self) -> dict:
        return {f: getattr(self, f) for f, _t in _HANDLE_FIELDS}

    @classmethod
    def from_dict(cls, d) -> "VirtualDiskHandle":
        if not isinstance(d, dict):
            raise TypeError("handle dict expected, got %s" % type(d).__name__)
        extra = set(d) - {f for f, _t in _HANDLE_FIELDS}
        if extra:
            raise ValueError("unknown handle fields: %s" % sorted(extra))
        vals = {}
        for f, typ in _HANDLE_FIELDS:
            if f not in d:
                if f in _BULK_DEFAULTS:
                    continue
                raise ValueError("handle field %r is missing" % f)
            v = d[f]
            if typ is float and isinstance(v, int) and not isinstance(v, bool):
                v = float(v)
            if typ is int and isinstance(v, bool):
                raise ValueError("handle field %r must be int, got bool" % f)
            if not isinstance(v, typ):
                raise ValueError("handle field %r must be %s, got %s"
                                 % (f, typ.__name__, type(v).__name__))
            vals[f] = v
        iid = vals["instance_id"]
        if len(iid) != 2 * layout.INSTANCE_ID_SIZE or set(iid) - set("0123456789abcdef"):
            raise ValueError("handle field 'instance_id' must be %d lowercase hex chars"
                             % (2 * layout.INSTANCE_ID_SIZE))
        if "bulk_batch_bytes" in vals:
            check_batch_bytes(vals["bulk_batch_bytes"])
        if "bulk_retries" in vals:
            check_retries(vals["bulk_retries"])
        return cls(**vals)


# =====================================================================
#  VirtualDisk
# =====================================================================

class VirtualDisk:
    def __init__(self, region, *, is_server, volume_size, cluster_size, master,
                 striped, n_stripes, lock_timeout, mac_metadata, mlock_info,
                 bulk=None, owner_token=None):
        self._region = region
        self._host = region.host
        self._is_server = is_server
        self._volume_size = volume_size
        self._cluster_size = cluster_size
        self._lock_timeout = check_timeout(lock_timeout)
        self._mac_metadata = bool(mac_metadata)
        self._mlock_info = dict(mlock_info)
        self._closed = False
        self._fatfs = None
        self._lockedfs = None
        self._total_size = region.size
        b = dict(_BULK_DEFAULTS)
        b.update(bulk or {})
        self._bulk_copy = bool(b["bulk_copy"])
        self._bulk_batch = check_batch_bytes(b["bulk_batch_bytes"])
        self._bulk_retries = check_retries(b["bulk_retries"])

        # ключ — только в памяти этого процесса (bytearray, чтобы затереть в close)
        self._master = bytearray(master) if master is not None else None
        # метка владельца: есть у объекта, который создал диск или стал владельцем;
        # владелец ли он СЕЙЧАС — решает control-область (роль передаётся)
        self._owner_token = owner_token
        self._owned_at_close = False

        self._tlock = self._host.make_thread_lock()   # ленивые поля этого объекта

        # замки двери по выведенным именам (до вьюх: сбой здесь ничего не держит)
        name = region.name
        self._lock = self._make_lock(meta_lock_name(name))
        self._striped = bool(striped)
        self._stripe_locks = [self._make_lock(stripe_lock_name(name, i))
                              for i in range(n_stripes)] if self._striped else []

        # persistent-вьюхи (держим на весь срок; освобождаем в close ДО segment_close)
        self._control_view = region.control_view()
        self._meta_view = region.meta_view()
        self._volume_view = region.volume_view()
        try:
            # --- кодек по крипто-параметрам из control-области ---
            self._codec = None
            params = layout.read_crypto_params(self._control_view)
            self._cipher_id = params["cipher_id"]
            self._integrity = params["integrity"]
            if len(self._meta_view) > 0 and (self._cipher_id != 0 or self._integrity != 0):
                cipher = crypto.CIPHER_BY_ID.get(self._cipher_id, "off")
                # без ключа кодек возможен только для «открытый том + crc» (attach без
                # ключа): crc ключа не требует; MAC-чекпоинт метаданных недоступен
                key = bytes(self._master) if self._master is not None \
                    else b"\x00" * layout.LIVE_KEY_SIZE
                self._codec = ClusterCodec(key, self._meta_view, cipher=cipher,
                                           integrity=self._integrity)
        except BaseException:
            self._release_views()
            raise

    def _make_lock(self, lname):
        raw = self._host.make_rw_lock(lname)
        return DiskLock(raw, lname, self._lock_timeout,
                        on_dead_writer=self._on_dead_writer,
                        on_acquired=self._after_acquire)

    # ------------------------------------------------------------------
    #  Фабрики
    # ------------------------------------------------------------------

    @classmethod
    def create(cls, config: DiskConfig, *, name=None, master_override=None,
               salt_override=None, ks_override=None) -> "VirtualDisk":
        """Создать диск (этот процесс — владелец сегмента). name перекрывает
        config.name; ни того ни другого — имя из случайных байтов двери."""
        host = get_host()
        name = name if name is not None else config.name
        if name is None:
            name = "vbd_" + host.random_bytes(8).hex()
        _check_name(name)

        geom = compute_geometry(config.size_bytes, config.cluster_size)
        integrity = _INTEGRITY_ID.get(config.integrity, INTEGRITY_CRC)
        cipher = config.encryption if config.encryption in crypto.CIPHERS else "off"
        needs_meta = (cipher != "off") or (integrity != INTEGRITY_OFF)
        meta_size = _sector_align((geom.count_of_clusters + 2) * layout.META_PER_CLUSTER) \
            if needs_meta else 0
        total = SharedRegion.total_size(meta_size, config.size_bytes)

        # --- (§18) проверка RAM ---
        if config.require_ram:
            avail = host.ram_available()
            if avail is not None and total > avail * _RAM_MARGIN:
                raise RAMError("not enough RAM: %d bytes requested, ~%d available"
                               % (total, avail))

        # --- происхождение живого мастер-ключа (до сегмента: ошибки ключа — дёшево) ---
        master, salt, ks = None, b"\x00" * layout.LIVE_SALT_SIZE, layout.KS_EPHEMERAL
        if needs_meta:
            if master_override is not None:
                master = bytes(master_override)
                if salt_override:
                    salt = bytes(salt_override)
                if ks_override is not None:
                    ks = ks_override
            else:
                ksrc = getattr(config, "key_source", "ephemeral")
                if ksrc == "password":
                    if not config.password:
                        raise CryptoError("key_source='password' requires password")
                    salt = host.random_bytes(layout.LIVE_SALT_SIZE)
                    pw = config.password
                    if isinstance(pw, str):
                        pw = pw.encode("utf-8")
                    master = crypto.key_from_password(pw, salt)
                    ks = layout.KS_PASSWORD
                elif ksrc == "external":
                    ek = config.external_key
                    if not ek or len(bytes(ek)) != layout.LIVE_KEY_SIZE:
                        raise CryptoError("key_source='external' requires a 32-byte "
                                          "external_key")
                    master = bytes(ek)
                    ks = layout.KS_EXTERNAL
                elif ksrc == "ephemeral":
                    master = host.random_bytes(layout.LIVE_KEY_SIZE)
                else:
                    raise CryptoError("unknown key_source %r" % (ksrc,))

        striped = bool(getattr(config, "striped_locks", False))
        n_stripes = layout.N_DATA_STRIPES if striped else 0

        region = SharedRegion.create_server(name, meta_size, config.size_bytes)
        mlocked = False
        try:
            cview = region.control_view()
            try:
                layout.write_header(cview, config.size_bytes, meta_size)
                if needs_meta:
                    cipher_id = crypto.CIPHER_ID.get(cipher, 0)
                    layout.write_crypto_params(cview, cipher_id, integrity,
                                               _key_check(master), layout.META_PER_CLUSTER)
                    layout.write_key_origin(cview, salt, ks)
                layout.write_lock_layout(cview, striped, n_stripes)
                layout.write_suspect(cview, layout.SUSPECT_OK)
                layout.reset_gen_hiwater(cview)
                layout.write_instance_id(cview, host.random_bytes(layout.INSTANCE_ID_SIZE))
                owner_token = host.random_bytes(layout.OWNER_SIZE)
                layout.write_owner(cview, owner_token)
            finally:
                cview.release()

            mlock_info = {"ok": False, "reason": "not requested"}
            if config.mlock:
                ok, reason = host.memory_lock(region.buffer)
                mlock_info = {"ok": bool(ok), "reason": reason}
                if ok:
                    mlocked = True
                elif config.mlock_strict:
                    raise MemlockError("memory lock failed: %s" % (reason,))

            disk = cls(region, is_server=True, volume_size=config.size_bytes,
                       cluster_size=config.cluster_size, master=master,
                       striped=striped, n_stripes=n_stripes,
                       lock_timeout=config.lock_timeout,
                       mac_metadata=config.mac_metadata, mlock_info=mlock_info,
                       bulk={"bulk_copy": config.bulk_copy,
                             "bulk_batch_bytes": config.bulk_batch_bytes,
                             "bulk_retries": config.bulk_retries},
                       owner_token=owner_token)
        except BaseException:
            # уборка за собой; исключение уходит дальше как есть
            if mlocked:
                host.memory_unlock(region.buffer)
            region.close()
            region.unlink()
            raise
        return disk

    @classmethod
    def attach(cls, handle, *, key=None, password=None, lock_timeout=None,
               mlock=False, take_ownership=False) -> "VirtualDisk":
        """Подключиться к существующему диску по ручке (VirtualDiskHandle или её
        to_dict()) — из любого процесса, которому дверь даёт сегмент и замки по
        имени. Ключ — key= (32 байта, см. export_key у владельца) или password=
        (для key_source="password"). Без ключа подключается только открытый том
        (encryption="off"; при integrity="crc" — без MAC-чекпоинта метаданных).
        Ручка другого экземпляра (диск пересоздан под тем же именем) -> RegionError;
        диск удалён владельцем -> VolumeGone. take_ownership=True — сразу стать
        владельцем (см. become_owner)."""
        if isinstance(handle, dict):
            handle = VirtualDiskHandle.from_dict(handle)
        if not isinstance(handle, VirtualDiskHandle):
            raise TypeError("VirtualDiskHandle or its to_dict() expected")
        if handle.format_version != layout.FORMAT_VERSION:
            raise RegionError("handle format %d is not supported (expected %d)"
                              % (handle.format_version, layout.FORMAT_VERSION))
        host = get_host()
        region = SharedRegion.attach_client(handle.name, handle.meta_size,
                                            handle.volume_size)
        mlocked = False
        try:
            cview = region.control_view()
            try:
                try:
                    hdr = layout.read_header(cview)
                except ValueError as e:
                    raise RegionError(str(e)) from None
                if hdr["version"] != layout.FORMAT_VERSION:
                    raise RegionError("segment %r has control format %d, this library "
                                      "speaks %d" % (handle.name, hdr["version"],
                                                     layout.FORMAT_VERSION))
                if layout.is_gone(cview):
                    raise VolumeGone("disk %r was destroyed by its owner" % handle.name)
                if layout.read_instance_id(cview).hex() != handle.instance_id:
                    raise RegionError("segment %r is another disk instance than the "
                                      "handle (destroyed and re-created?)" % handle.name)
                if hdr["volume_size"] != handle.volume_size:
                    raise RegionError("handle volume_size does not match the segment")
                params = layout.read_crypto_params(cview)
                if params["meta_size"] != handle.meta_size:
                    raise RegionError("handle meta_size does not match the segment")
                striped, n_stripes = layout.read_lock_layout(cview)
                if striped != handle.striped or n_stripes != handle.n_stripes:
                    raise RegionError("handle lock layout does not match the segment")
                salt, _ks = layout.read_key_origin(cview)
            finally:
                cview.release()

            master = None
            if key is not None:
                master = bytes(key)
                if len(master) != layout.LIVE_KEY_SIZE:
                    raise CryptoError("key must be %d bytes" % layout.LIVE_KEY_SIZE)
            elif password is not None:
                pw = password.encode("utf-8") if isinstance(password, str) else bytes(password)
                master = crypto.key_from_password(pw, salt)

            kc = params["key_check"]
            if master is not None:
                if kc is None:
                    raise CryptoError("this disk has no key; do not pass key=/password=")
                if not hmac.compare_digest(kc, _key_check(master)):
                    raise CryptoError("wrong key for disk %r" % handle.name)
            elif params["cipher_id"] != 0 or params["integrity"] == INTEGRITY_MAC:
                raise CryptoError("disk %r is encrypted/authenticated: pass key= "
                                  "(owner's export_key()) or password=" % handle.name)

            mlock_info = {"ok": False, "reason": "not requested"}
            if mlock:
                ok, reason = host.memory_lock(region.buffer)
                mlock_info = {"ok": bool(ok), "reason": reason}
                mlocked = bool(ok)

            disk = cls(region, is_server=False, volume_size=handle.volume_size,
                       cluster_size=0, master=master, striped=striped,
                       n_stripes=n_stripes,
                       lock_timeout=lock_timeout if lock_timeout is not None
                       else handle.lock_timeout,
                       mac_metadata=master is not None, mlock_info=mlock_info,
                       bulk={"bulk_copy": handle.bulk_copy,
                             "bulk_batch_bytes": handle.bulk_batch_bytes,
                             "bulk_retries": handle.bulk_retries})
        except BaseException:
            if mlocked:
                host.memory_unlock(region.buffer)
            region.close()
            raise
        if take_ownership:
            try:
                disk.become_owner()
            except BaseException:
                disk.close()
                raise
        return disk

    # ------------------------------------------------------------------
    #  Публичное: свойства
    # ------------------------------------------------------------------

    @property
    def handle(self) -> VirtualDiskHandle:
        return VirtualDiskHandle(
            name=self._region.name, total_size=self._total_size,
            volume_size=self._volume_size, meta_size=self._region.meta_size,
            striped=self._striped, n_stripes=len(self._stripe_locks),
            cipher_id=self._cipher_id, integrity=self._integrity,
            lock_timeout=self._lock_timeout,
            instance_id=layout.read_instance_id(self._control_view).hex(),
            bulk_copy=self._bulk_copy,
            bulk_batch_bytes=self._bulk_batch, bulk_retries=self._bulk_retries)

    def set_bulk_defaults(self, *, copy=None, batch_bytes=None, retries=None) -> None:
        """Умолчания длинных операций для ЭТОГО объекта диска (см. export_image)."""
        if batch_bytes is not None:
            self._bulk_batch = check_batch_bytes(batch_bytes)
        if retries is not None:
            self._bulk_retries = check_retries(retries)
        if copy is not None:
            self._bulk_copy = bool(copy)

    @property
    def is_server(self):
        """Владелец ли этот объект диска СЕЙЧАС (роль передаётся: become_owner)."""
        if self._closed:
            return False
        return self._owner_token is not None and not layout.is_gone(self._control_view) \
            and hmac.compare_digest(layout.read_owner(self._control_view),
                                    self._owner_token)

    @property
    def instance_id(self) -> str:
        """Идентификатор экземпляра диска (32 hex-символа; случайный при создании)."""
        return layout.read_instance_id(self._control_view).hex()

    def owner_id(self) -> str:
        """Метка текущего владельца (32 hex-символа) — для become_owner(expected=…)."""
        return layout.read_owner(self._control_view).hex()

    def become_owner(self, expected=None) -> str:
        """Сделать этот объект владельцем диска: ему разрешается destroy(), прежний
        владелец получает OwnershipError на destroy() и is_server == False.
        Атомарно (compare-and-set под замком метаданных): expected — метка владельца
        (owner_id()), которую вызывающий видел; если владелец уже другой ->
        OwnershipError (из двух одновременных претендентов с одним expected побеждает
        один). expected=None — забрать роль безусловно. Кто и когда передаёт роль —
        решает хозяин. Возвращает новую метку владельца."""
        if expected is not None:
            if isinstance(expected, (bytes, bytearray)):
                expected = bytes(expected).hex()
            if not isinstance(expected, str) or len(expected) != 2 * layout.OWNER_SIZE:
                raise ValueError("expected must be an owner_id() string")
        token = self._host.random_bytes(layout.OWNER_SIZE)
        with self._lock.write(check=False):
            cur = layout.read_owner(self._control_view)
            if expected is not None and not hmac.compare_digest(cur.hex(), expected):
                raise OwnershipError("disk %r: owner changed (expected %s, now %s)"
                                     % (self.name, expected, cur.hex()))
            layout.write_owner(self._control_view, token)
        self._owner_token = token
        return token.hex()

    @property
    def locked(self):
        """Залочена ли память сегмента от свопа в ЭТОМ процессе."""
        return self._mlock_info.get("ok", False)

    @property
    def name(self):
        return self._region.name

    @property
    def encrypted(self):
        return self._codec is not None and self._codec.cipher != "off"

    def export_key(self) -> bytes:
        """Мастер-ключ диска (32 байта) — чтобы хозяин передал его другим процессам
        (attach(key=…)) или сохранил для restore. В сегменте ключа нет."""
        if self._master is None:
            raise CryptoError("this disk object has no key")
        return bytes(self._master)

    def volume_view(self):
        return self._volume_view

    def generation(self) -> int:
        """Поколение тома: растёт при любой правке (для быстрых проверок «менялось ли»)."""
        return layout.read_gen(self._control_view)

    def info(self) -> dict:
        """Сводка о диске (простые данные)."""
        params = layout.read_crypto_params(self._control_view)
        _salt, ks = layout.read_key_origin(self._control_view)
        return {
            "name": self.name,
            "is_server": self.is_server,
            "instance_id": self.instance_id,
            "owner_id": self.owner_id(),
            "gone": layout.is_gone(self._control_view),
            "volume_size": self._volume_size,
            "meta_size": self._region.meta_size,
            "total_size": self._total_size,
            "cluster_size": self._cluster_size or None,
            "encrypted": self.encrypted,
            "cipher": crypto.CIPHER_BY_ID.get(params["cipher_id"], "off"),
            "integrity": _INTEGRITY_NAME.get(params["integrity"], "off"),
            "has_key": self._master is not None,
            "key_source": _KS_NAME.get(ks, "ephemeral") if params["key_check"] else None,
            "striped": self._striped,
            "n_stripes": len(self._stripe_locks),
            "lock_timeout": self._lock_timeout,
            "mlock": dict(self._mlock_info),
            "generation": layout.read_gen(self._control_view),
            "epoch": layout.read_epoch(self._control_view),
            "bulk": {"copy": self._bulk_copy, "batch_bytes": self._bulk_batch,
                     "retries": self._bulk_retries},
            "hiwater": layout.read_hiwater(self._control_view),
            "suspect": self.suspect_state(),
        }

    # ------------------------------------------------------------------
    #  Замки
    # ------------------------------------------------------------------

    @contextmanager
    def read_lock(self, timeout=None):
        """Read-лок метаданных диска (конечный таймаут; None — из конфигурации)."""
        try:
            self._lock.acquire_read(True, timeout)
        except PreviousWriterDied as e:
            raise self._after_dead_writer(e) from e
        try:
            yield
        finally:
            self._lock.release_read()

    @contextmanager
    def write_lock(self, timeout=None):
        """Write-лок метаданных диска. В Фазе B НЕ исключает фазу данных чужих
        записей (она идёт под полосами) — для полного эксклюзива см. exclusive()."""
        try:
            self._lock.acquire_write(True, timeout)
        except PreviousWriterDied as e:
            raise self._after_dead_writer(e) from e
        try:
            yield
        finally:
            self._lock.release_write()

    @contextmanager
    def exclusive(self, timeout=None):
        """Полный эксклюзив диска: Фаза A — write-лок; Фаза B — все полосы + метаданные."""
        try:
            cm = self._exclusive(True, timeout)
            cm.__enter__()
        except PreviousWriterDied as e:
            raise self._after_dead_writer(e) from e
        try:
            yield
        finally:
            cm.__exit__(None, None, None)

    def _consistent(self, check=True, timeout=None):
        """Консистентный срез META+том для чтения: Фаза A — read-лок метаданных
        (писатели ждут); Фаза B — заморозка всех полос и метаданных."""
        if not self._striped:
            return self._lock.read(check, timeout)
        return freeze(self._stripe_locks, self._lock, check, timeout)

    def _exclusive(self, check=True, timeout=None):
        if not self._striped:
            return self._lock.write(check, timeout)
        return freeze(self._stripe_locks, self._lock, check, timeout)

    # совместимость: incremental.CaptureContext зовёт _snapshot_freeze
    def _snapshot_freeze(self):
        return self._consistent()

    def _guarded(self, fn):
        """Запустить операцию; если дверь сообщила о мёртвом писателе — (все замки
        операции уже отпущены) проверить том и поднять VolumeSuspect."""
        try:
            return fn()
        except PreviousWriterDied as e:
            raise self._after_dead_writer(e) from e

    # ------------------------------------------------------------------
    #  «Подозрительный» том
    # ------------------------------------------------------------------

    def suspect_state(self) -> dict:
        """{"state": "ok|pending|verified|damaged", "errors", "warnings", "message"}."""
        st = layout.read_suspect(self._control_view)
        st["state"] = _SUSPECT_NAME.get(st["state"], "pending")
        return st

    def _on_dead_writer(self, lock_name):
        layout.write_suspect(self._control_view, layout.SUSPECT_PENDING,
                             message="previous writer died holding lock %r" % lock_name)

    def _after_acquire(self, check):
        """Зовётся DiskLock после каждого захвата: удалённый диск — всегда отказ;
        «подозрительный» том — только при check."""
        if self._control_view[layout.OFF_GONE]:
            raise VolumeGone("disk %r was destroyed by its owner; only close() is left"
                             % self.name)
        if check:
            self._check_suspect()

    def _check_suspect(self):
        st = self._control_view[layout.OFF_SUSPECT]
        if st == layout.SUSPECT_PENDING or st == layout.SUSPECT_DAMAGED:
            s = self.suspect_state()
            raise VolumeSuspect(
                "volume %r is suspect (%s): %s — run check_volume(); after fixing or "
                "accepting the damage call clear_suspect()"
                % (self.name, s["state"], s["message"] or "no details"), s["state"], s)

    def _dead_writer_retries(self):
        # умерший писатель мог держать ВСЕ замки диска (эксклюзив Фазы B: полосы +
        # метаданные) — дверь сообщит о каждом по разу; плюс запас на новые смерти
        return len(self._stripe_locks) + 3

    def _after_dead_writer(self, exc):
        """Прошлый писатель умер: проверить том и вернуть VolumeSuspect (не бросает)."""
        for _attempt in range(self._dead_writer_retries()):
            try:
                report = self._check_volume_once(True, str(exc), None, self._bulk_opts())
            except PreviousWriterDied as again:
                exc = again
                continue
            except (LockError, VolumeChanged) as le:
                return VolumeSuspect(
                    "previous writer of %r died; the volume check could not run: %s"
                    % (self.name, le), "pending", {"cause": str(exc), "error": str(le)})
            return VolumeSuspect(
                "previous writer of %r died mid-write; volume %s (%d errors, %d "
                "warnings)" % (self.name, report["state"], len(report["errors"]),
                               len(report["warnings"])), report["state"], report)
        return VolumeSuspect("writers of %r keep dying; volume check did not complete"
                             % self.name, "pending", {"cause": str(exc)})

    def check_volume(self, deep=True, *, progress=None, copy=None, batch_bytes=None,
                     retries=None) -> dict:
        """Проверить том: структура под вегетативным бюджетом; при deep — ещё и
        чтение всех кластеров файлов через кодек (CRC/MAC).

        Длинная операция (см. «Длинные операции» в README):
          copy=True  — срез тома под замком (коротко), проверка по копии без замка;
          copy=False — структура под замком, чтение данных батчами под замком со
                       сверкой (эпоха, поколение); том изменился — перезапуск
                       (retries раз), потом VolumeChanged;
          progress(done, total, phase) -> True отменяет (OperationCancelled).
        Фазы: "copy" (только copy=True), "check" (байты кластеров файлов).

        Обновляет флаг «подозрительного» тома для всех процессов — только если за
        время проверки его не поменяли другие (иначе предупреждение в отчёте):
          ошибок нет  -> "verified" (если том был помечен) / "ok" (если не был);
          есть ошибки -> "damaged" (операции блокируются до clear_suspect()).
        Возвращает отчёт: {"state", "ok", "errors", "warnings", "damaged_files",
        "entries", "files_checked", "clusters_checked", "lost_clusters",
        "fsinfo_free", "actual_free", "cause", "mode"}."""
        opts = self._bulk_opts(copy, batch_bytes, retries)
        for _attempt in range(self._dead_writer_retries()):
            try:
                return self._check_volume_once(deep, "", progress, opts)
            except PreviousWriterDied:
                continue
        raise VolumeSuspect("writers of %r keep dying; volume check did not complete"
                            % self.name, "pending")

    def _check_volume_once(self, deep, cause, progress, opts):
        # PreviousWriterDied отсюда НЕ превращается в VolumeSuspect (это делают
        # вызывающие циклы), поэтому замки — напрямую, без _guarded
        copy, batch_bytes, retries = opts
        vs = self._volume_size
        if copy:
            self._tick(progress, 0, vs, "copy")
            with self._consistent(check=False):
                seen = self._control_view[layout.OFF_SUSPECT]
                meta = bytearray(self._meta_view) if self._codec is not None else None
                vol = bytearray(self._volume_view[:vs])
            self._tick(progress, vs, vs, "copy")
            codec = self._codec.with_meta(meta) if meta is not None else None
            rep, fat, files = self._scan_structure(vol, codec)
            if deep and fat is not None:
                self._deep_verify(fat, files, rep, progress, batch_bytes, None)
        else:
            for _attempt in range(retries + 1):
                with self._consistent(check=False):
                    seen = self._control_view[layout.OFF_SUSPECT]
                    stamp = layout.read_stamp(self._control_view)
                    rep, fat, files = self._scan_structure(self._volume_view, self._codec)
                if not deep or fat is None:
                    break
                if self._deep_verify(fat, files, rep, progress, batch_bytes, stamp):
                    break
            else:
                raise VolumeChanged("volume %r kept changing during check_volume "
                                    "(copy=False, %d retries)" % (self.name, retries))
        rep["cause"] = cause
        rep["mode"] = "copy" if copy else "batched"
        self._commit_check(rep, cause, seen)
        return rep

    def _commit_check(self, rep, cause, seen):
        """Записать итог проверки в флаг тома — compare-and-set: только если флаг
        не менялся с момента среза."""
        with self._lock.write(check=False):
            prev = self._control_view[layout.OFF_SUSPECT]
            if prev != seen:
                rep["warnings"].append(
                    "suspect state changed during the check (%s -> %s); flag not updated"
                    % (_SUSPECT_NAME.get(seen, "?"), _SUSPECT_NAME.get(prev, "?")))
                rep["state"] = _SUSPECT_NAME.get(prev, "pending")
                state = None
            elif rep["errors"]:
                state = layout.SUSPECT_DAMAGED
                msg = rep["errors"][0]
            elif prev != layout.SUSPECT_OK or cause:
                state = layout.SUSPECT_VERIFIED
                msg = "verified: structure intact, %d warning(s)" % len(rep["warnings"])
            else:
                state = layout.SUSPECT_OK
                msg = ""
            if state is not None:
                layout.write_suspect(self._control_view, state, len(rep["errors"]),
                                     len(rep["warnings"]), msg)
                rep["state"] = _SUSPECT_NAME[state]
        self._forget_fat()               # FAT могла быть переписана мёртвым писателем

    def _forget_fat(self):
        self._tlock.acquire(self._lock_timeout)
        try:
            self._fatfs = None
            self._lockedfs = None
        finally:
            self._tlock.release()

    def _scan_structure(self, vol, codec):
        """Структурная часть проверки над вьюхой тома (живой или копией): BPB, дерево
        (validate_tree), цепочки, потерянные кластеры, FSInfo. Возвращает
        (отчёт, fat | None, файлы [(путь, первый кластер, число кластеров)])."""
        from .fs import validate_tree
        from . import vegetative
        rep = {"ok": True, "errors": [], "warnings": [], "damaged_files": [],
               "entries": 0, "files_checked": 0, "clusters_checked": 0,
               "lost_clusters": 0, "fsinfo_free": None, "actual_free": None}
        files = []
        try:
            fat = Fat32.open(vol, self._volume_size, codec=codec)
        except FSCorruptionError as e:
            _report_err(rep, "boot sector/BPB: %s" % e)
            return rep, None, files
        try:
            rep["entries"] = validate_tree(
                fat, vegetative.Budget(vegetative.live_limits(self._volume_size)))
        except (FSCorruptionError, VegetativeExhaustionError, IntegrityError, MacError) as e:
            _report_err(rep, "directory tree: %s: %s" % (type(e).__name__, e))
            return rep, None, files

        budget = vegetative.Budget(vegetative.live_limits(self._volume_size))
        reachable = set()
        try:
            self._walk_with_paths(fat, budget, reachable, rep, files)
        except VegetativeExhaustionError as e:
            _report_err(rep, "structure scan: %s: %s" % (type(e).__name__, e))
            return rep, None, files

        # потерянные кластеры: заняты в FAT, но ни одна запись на них не ссылается
        lost = 0
        free = 0
        for c in range(2, fat.geom.max_valid_cluster + 1):
            v = fat.get_fat(c)
            if v == 0:
                free += 1
            elif v != C.FAT_BAD and c not in reachable:
                lost += 1
        rep["lost_clusters"] = lost
        rep["actual_free"] = free
        if lost:
            rep["warnings"].append("%d lost cluster(s): allocated but unreferenced "
                                   "(repair_volume() frees them)" % lost)
        fsi_free, _nxt = fat.read_fsinfo()
        rep["fsinfo_free"] = fsi_free
        if fsi_free != 0xFFFFFFFF and fsi_free != free:
            rep["warnings"].append("FSInfo free count %d != actual %d (repair_volume() "
                                   "fixes it)" % (fsi_free, free))
        return rep, fat, files

    @staticmethod
    def _walk_with_paths(fat, budget, reachable, rep, files):
        from .directory import Directory
        stack = [("/", fat.geom.root_cluster)]
        while stack:
            path, start = stack.pop()
            for c in fat.follow_chain(start):
                reachable.add(c)
            for e in Directory(fat, start).entries():
                budget.stress(1)
                if e.name in (".", "..") or e.is_volume_label:
                    continue
                p = path.rstrip("/") + "/" + e.name
                if e.is_dir:
                    if e.first_cluster >= 2:
                        stack.append((p, e.first_cluster))
                    continue
                if e.first_cluster < 2:
                    continue
                rep["files_checked"] += 1
                n = 0
                try:
                    for c in fat.follow_chain(e.first_cluster):
                        reachable.add(c)
                        n += 1
                except FSCorruptionError as ex:
                    _report_damaged(rep, p, ex)
                    continue
                files.append((p, e.first_cluster, n))

    def _deep_verify(self, fat, files, rep, progress, batch_bytes, stamp):
        """Прочитать все кластеры файлов через кодек (CRC/MAC) батчами по
        batch_bytes. stamp=None — fat над копией, без замков; иначе — fat над живым
        томом: каждый батч под консистентным срезом со сверкой (эпоха, поколение).
        True — дошли до конца; False — том изменился (нужен перезапуск)."""
        from . import vegetative
        budget = vegetative.Budget(vegetative.live_limits(self._volume_size))
        cs = fat.geom.cluster_size
        per = max(1, batch_bytes // cs)
        total = sum(n for _p, _f, n in files) * cs
        st = {"fi": 0, "it": None, "pos": 0, "done": 0, "checked": 0, "errors": []}

        def step():
            left = per
            while left > 0 and st["fi"] < len(files):
                path, first, n = files[st["fi"]]
                if st["it"] is None:
                    st["it"] = fat.follow_chain(first)
                    st["pos"] = 0
                try:
                    for c in st["it"]:
                        budget.stress(1)
                        fat.read_cluster(c)
                        st["pos"] += 1
                        st["checked"] += 1
                        left -= 1
                        if left == 0:
                            break
                    else:
                        st["fi"] += 1
                        st["it"] = None
                        st["done"] += n
                        continue
                    if st["pos"] >= n:           # ровно на границе файла
                        st["fi"] += 1
                        st["it"] = None
                        st["done"] += n
                except (IntegrityError, MacError, FSCorruptionError) as ex:
                    st["errors"].append((path, ex))
                    st["fi"] += 1
                    st["it"] = None
                    st["done"] += n

        self._tick(progress, 0, total, "check")
        try:
            while st["fi"] < len(files):
                if stamp is None:
                    step()
                else:
                    with self._consistent(check=False):
                        if layout.read_stamp(self._control_view) != stamp:
                            return False
                        step()
                pos = st["pos"] if st["it"] is not None else 0
                self._tick(progress, (st["done"] + pos) * cs, total, "check")
        except VegetativeExhaustionError as e:
            _report_err(rep, "deep scan: %s: %s" % (type(e).__name__, e))
        rep["clusters_checked"] = st["checked"]
        for path, ex in st["errors"]:
            _report_damaged(rep, path, ex)
        return True

    def repair_volume(self, *, progress=None, copy=None, batch_bytes=None,
                      retries=None) -> dict:
        """Вылечить то, что лечится механически и безопасно: освободить потерянные
        кластеры и исправить счётчик свободных в FSInfo. Повреждённые файлы (CRC/MAC)
        НЕ трогает — их список в отчёте; хозяин удаляет их или восстанавливает том из
        снапшота/кадров. Если структура дерева повреждена — ничего не меняет.
        Возвращает отчёт повторной (глубокой) проверки (см. check_volume; параметры
        длинной операции — для обеих проверок)."""
        kw = dict(progress=progress, copy=copy, batch_bytes=batch_bytes, retries=retries)
        before = self.check_volume(deep=False, **kw)
        if not before["ok"]:
            return before
        with self._exclusive(check=False):
            fat = Fat32.open(self._volume_view, self._volume_size, codec=self._codec)
            fat._ctrl = self._control_view
            reachable = self._reachable_clusters(fat)
            free = 0
            for c in range(2, fat.geom.max_valid_cluster + 1):
                v = fat.get_fat(c)
                if v != 0 and v != C.FAT_BAD and c not in reachable:
                    fat.set_fat(c, 0)
                    v = 0
                if v == 0:
                    free += 1
            _old_free, nxt = fat.read_fsinfo()
            fat.write_fsinfo(free_count=free, next_free=nxt)
        self._forget_fat()
        if self._mac_metadata:
            self.seal_metadata()
        return self.check_volume(deep=True, **kw)

    @staticmethod
    def _reachable_clusters(fat):
        from .directory import Directory
        reachable = set()
        stack = [fat.geom.root_cluster]
        while stack:
            start = stack.pop()
            reachable.update(fat.follow_chain(start))
            for e in Directory(fat, start).entries():
                if e.name in (".", "..") or e.is_volume_label or e.first_cluster < 2:
                    continue
                if e.is_dir:
                    stack.append(e.first_cluster)
                else:
                    reachable.update(fat.follow_chain(e.first_cluster))
        return reachable

    def clear_suspect(self) -> None:
        """Снять флаг «подозрительного» тома (хозяин принял решение: том проверен,
        повреждённое удалено/восстановлено, или работаем дальше на свой риск)."""
        layout.write_suspect(self._control_view, layout.SUSPECT_OK)

    # ------------------------------------------------------------------
    #  Файловая система
    # ------------------------------------------------------------------

    def format_fs(self, cluster_size=None, label="NO NAME", serial=0):
        cs = cluster_size or self._cluster_size or 4096

        def op():
            with self._exclusive(check=False):
                fat = Fat32.format(self._volume_view, self._volume_size, cs, label,
                                   serial, codec=self._codec, now=self._host.now_unix())
                fat._ctrl = self._control_view   # трекер gen/hiwater
                layout.bump_epoch(self._control_view)
                layout.reset_gen_hiwater(self._control_view)
                layout.write_suspect(self._control_view, layout.SUSPECT_OK)
                self._set_fat(fat)
        self._guarded(op)
        if self._mac_metadata:
            self.seal_metadata()
        return self.fs

    def _set_fat(self, fat):
        self._tlock.acquire(self._lock_timeout)
        try:
            self._fatfs = fat
            self._lockedfs = None
            self._cluster_size = fat.geom.cluster_size
        finally:
            self._tlock.release()

    def _ensure_fat(self):
        fat = self._fatfs
        if fat is not None:
            return fat
        with self._lock.read(check=False):
            fat = Fat32.open(self._volume_view, self._volume_size, codec=self._codec)
            fat._ctrl = self._control_view   # трекер gen/hiwater
        self._tlock.acquire(self._lock_timeout)
        try:
            if self._fatfs is None:
                self._fatfs = fat
                if not self._cluster_size:
                    self._cluster_size = fat.geom.cluster_size
            return self._fatfs
        finally:
            self._tlock.release()

    @property
    def fs(self):
        fs = self._lockedfs
        if fs is not None:
            return fs
        base = FileSystem(self._ensure_fat(), clock=self._host.now_unix)
        if self._striped:
            from .striped import StripedFileSystem
            fs = StripedFileSystem(base, self._lock, self._stripe_locks, self._guarded)
        else:
            fs = LockedFileSystem(base, self._lock.read, self._lock.write, self._guarded)
        self._tlock.acquire(self._lock_timeout)
        try:
            if self._lockedfs is None:
                self._lockedfs = fs
            return self._lockedfs
        finally:
            self._tlock.release()

    # --- уровень 2: MAC-чекпоинт метаданных ФС (BPB/FSInfo/бэкап/FAT) ---

    def _first_data_byte(self):
        g = self._ensure_fat().geom
        return g.first_data_sector * g.bytes_per_sector

    def seal_metadata(self) -> bool:
        """Запечатать метаданные ФС: keyed-BLAKE2b над BPB/FSInfo/FAT, тег — в
        control-область. Нужен ключ. Чекпоинт: вызывать в спокойный момент (после
        форматирования — авто; перед персистом/на границе сессии)."""
        if self._codec is None or self._master is None:
            return False
        fdb = self._first_data_byte()

        def op():
            with self._lock.write():
                tag = self._codec.metadata_mac(self._volume_view, fdb)
                layout.write_metadata_mac(self._control_view, tag)
        self._guarded(op)
        return True

    def verify_metadata(self):
        """Проверить MAC-чекпоинт метаданных. True — сошёлся; None — нечего
        проверять (нет ключа/не запечатано); MacError — порча/подмена с момента печати."""
        if self._codec is None or self._master is None:
            return None
        sealed, tag = layout.read_metadata_mac(self._control_view)
        if not sealed:
            return None
        fdb = self._first_data_byte()

        def op():
            with self._lock.read():
                return self._codec.metadata_mac(self._volume_view, fdb)
        got = self._guarded(op)
        if not hmac.compare_digest(tag, got):
            raise MacError("file-system metadata (BPB/FSInfo/FAT) does not match its "
                           "MAC checkpoint: damaged or tampered")
        return True

    # ------------------------------------------------------------------
    #  Дампы, снапшоты, образы — на входе и выходе только байты
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    #  Длинные операции: export_image, save_dump, check_volume, load_volume
    # ------------------------------------------------------------------
    #
    # copy=True  — консистентный срез тома копируется под замком (коротко: memcpy),
    #              дальше вся работа по копии без замка; +1 объём тома в памяти.
    # copy=False — без копии: батчи по batch_bytes, каждый под консистентным срезом;
    #              между батчами сверяется (эпоха, поколение); том изменился —
    #              перезапуск с нуля, не больше retries раз, потом VolumeChanged.
    # progress(done, total, phase) зовётся БЕЗ замков; вернул True — отмена
    # (OperationCancelled), том не меняется.

    def _bulk_opts(self, copy=None, batch_bytes=None, retries=None):
        return (self._bulk_copy if copy is None else bool(copy),
                check_batch_bytes(self._bulk_batch if batch_bytes is None
                                  else batch_bytes),
                check_retries(self._bulk_retries if retries is None else retries))

    @staticmethod
    def _tick(progress, done, total, phase):
        if progress is not None and progress(done, total, phase):
            raise OperationCancelled("%s cancelled by the progress callback at %d of %d "
                                     "bytes" % (phase, done, total))

    @staticmethod
    def _batches(geom, vol_size, batch_bytes):
        """Диапазоны тома по границам кластеров: (a, b, c1, c2) — байты [a, b),
        кластеры [c1, c2). Первый батч несёт ещё и служебную область (BPB/FAT),
        последний — хвост тома за последним кластером."""
        cs = geom.cluster_size
        per = max(1, batch_bytes // cs)
        maxc = geom.max_valid_cluster
        pos, c = 0, 2
        while c <= maxc:
            c2 = min(maxc + 1, c + per)
            end = vol_size if c2 > maxc else geom.cluster_offset(c2 - 1) + cs
            yield pos, end, c, c2
            pos, c = end, c2

    @staticmethod
    def _plain_into(src, dst, d0, a, b, c1, c2, geom, codec):
        """dst[d0:d0+(b-a)] = открытый текст тома src[a:b] (src и dst могут быть
        одним буфером при d0 == a — расшифровка на месте)."""
        if not (dst is src and d0 == a):
            dst[d0:d0 + (b - a)] = src[a:b]
        if codec is None or codec.cipher == "off":
            return
        cs = geom.cluster_size
        for c in range(c1, c2):
            if codec.get_version(c) > 0:
                o = geom.cluster_offset(c)
                d = d0 + (o - a)
                dst[d:d + cs] = codec.decode(c, bytes(src[o:o + cs]))

    def _bulk_read(self, phase, start, decrypt, progress, opts):
        """Прочитать весь том батчами (открытым текстом при decrypt). start() зовётся
        в начале каждой попытки и возвращает (target, toff, emit):
          target — bytearray, куда класть том по смещению toff (или None);
          emit(view) — получатель батча по порядку (или None)."""
        copy, batch_bytes, retries = opts
        vs = self._volume_size
        live_codec = self._codec if decrypt else None
        if copy:
            target, toff, emit = start()
            self._tick(progress, 0, vs, "copy")

            def grab():
                with self._consistent():
                    meta = bytearray(self._meta_view) if live_codec is not None else None
                    if target is None:
                        return meta, bytearray(self._volume_view[:vs]), 0
                    target[toff:toff + vs] = self._volume_view[:vs]
                    return meta, target, toff
            meta, buf, off = self._guarded(grab)
            self._tick(progress, vs, vs, "copy")
            codec = live_codec.with_meta(meta) if meta is not None else None
            mv = memoryview(buf)
            try:
                vol = mv[off:off + vs]
                try:
                    geom = Fat32.open(vol, vs).geom
                    self._tick(progress, 0, vs, phase)
                    for a, b, c1, c2 in self._batches(geom, vs, batch_bytes):
                        self._plain_into(vol, vol, a, a, b, c1, c2, geom, codec)
                        if emit is not None:
                            emit(vol[a:b])
                        self._tick(progress, b, vs, phase)
                finally:
                    vol.release()
            finally:
                mv.release()
            return

        for _attempt in range(retries + 1):
            target, toff, emit = start()
            st = {"stamp": None, "geom": None, "batches": None, "i": 0}

            def one():
                with self._consistent():
                    cur = layout.read_stamp(self._control_view)
                    if st["stamp"] is None:
                        st["stamp"] = cur
                        st["geom"] = Fat32.open(self._volume_view, vs).geom
                        st["batches"] = list(self._batches(st["geom"], vs, batch_bytes))
                    elif cur != st["stamp"]:
                        return None
                    a, b, c1, c2 = st["batches"][st["i"]]
                    if target is None:
                        out = bytearray(b - a)
                        self._plain_into(self._volume_view, out, 0, a, b, c1, c2,
                                         st["geom"], live_codec)
                        return out
                    self._plain_into(self._volume_view, target, toff + a, a, b, c1, c2,
                                     st["geom"], live_codec)
                    return b""

            self._tick(progress, 0, vs, phase)
            changed = False
            while st["batches"] is None or st["i"] < len(st["batches"]):
                chunk = self._guarded(one)
                if chunk is None:
                    changed = True
                    break
                b = st["batches"][st["i"]][1]
                st["i"] += 1
                if emit is not None:
                    emit(chunk)
                self._tick(progress, b, vs, phase)
            if not changed:
                return
        raise VolumeChanged("volume %r kept changing during %s (copy=False, %d retries)"
                            % (self.name, phase, retries))

    def _plaintext_image(self, fat=None) -> bytes:
        """Открытый образ тома (совместимость: то же, что export_image(fmt="img"))."""
        return bytes(self.export_image(fmt="img"))

    def save_dump(self, *, master_key=None, password=None, compress=True,
                  cipher="shake256", progress=None, copy=None, batch_bytes=None,
                  retries=None) -> bytes:
        """Портируемый дамп (открытый образ, пере-шифрованный своим ключом/паролем).
        Длинная операция (параметры — см. export_image). Фазы: "copy" (только
        copy=True), "dump" (расшифровка + сжатие батчами). Шифрование и MAC дампа —
        одним шагом в конце (формат дампа не меняется).
        Память: copy=True — копия тома + дамп; copy=False — только дамп (без сжатия
        — ещё открытый том)."""
        opts = self._bulk_opts(copy, batch_bytes, retries)
        box = {}

        def start():
            box["w"] = _dump.DumpWriter(self._volume_size, master_key=master_key,
                                        password=password, compress=compress,
                                        cipher=cipher)
            return None, 0, box["w"].feed
        self._bulk_read("dump", start, True, progress, opts)
        return box["w"].finish()

    def snapshot(self) -> bytes:
        """Сырой консистентный снапшот тома (META+шифротекст) + заголовок с солью.
        Ключ в снапшот НЕ попадает. Сохранить его в файл — забота хозяина."""
        from . import snapshot as _snap
        self._ensure_fat()

        def op():
            with self._consistent():
                return bytes(self._meta_view), bytes(self._volume_view)
        meta, vol = self._guarded(op)
        params = layout.read_crypto_params(self._control_view)
        salt, ks = layout.read_key_origin(self._control_view)
        header = _snap.build_header(params["cipher_id"], params["integrity"], ks, salt,
                                    self._cluster_size or 4096, len(meta), len(vol))
        return header + meta + vol

    # --- инкрементальные снапшоты (I/P-кадры) ---

    def capture_context(self, keyframe_interval=10, compress_i=True, compress_p=False):
        """Создать контекст захвата (ведёт свою дельта-цепочку). Кадры — байты через
        ctx.capture_i() / ctx.capture_p_or_i(); хранение — забота хозяина."""
        from . import incremental
        return incremental.CaptureContext(self, keyframe_interval=keyframe_interval,
                                          compress_i=compress_i, compress_p=compress_p)

    @classmethod
    def restore_frames(cls, i_frame, p_frames, *, password=None, key=None, mlock=True,
                       validate=True, name=None, lock_timeout=None) -> "VirtualDisk":
        """Восстановить диск из I-кадра и списка P-кадров (одной операцией). Недоверенный
        вход проходит вегетативную защиту и validate_tree; ключ приносит хозяин."""
        from . import incremental
        return incremental.restore_frames(i_frame, p_frames, password=password, key=key,
                                          mlock=mlock, validate=validate, name=name,
                                          lock_timeout=lock_timeout)

    def export_image(self, *, fmt="img", partitioned=False, decrypt=True, progress=None,
                     copy=None, batch_bytes=None, retries=None) -> bytearray:
        """Том как байты файла-образа (bytearray — образ собирается в одном буфере,
        без второй полной копии). fmt: "img" (голый том), "img-mbr" (том + MBR),
        "vhd" (MBR + VHD-футер, Windows монтирует нативно). decrypt=True — открытый
        том (читается обычным софтом); False — сырой шифротекст. Записать байты в
        файл — забота хозяина.

        Длинная операция (умолчания — DiskConfig.bulk_* / set_bulk_defaults):
          copy        — True: срез под замком в буфер образа, расшифровка без замка;
                        False: батчи под замком со сверкой (эпоха, поколение);
          batch_bytes — шаг батча и прогресса (по умолчанию 100 МиБ);
          retries     — перезапусков при изменении тома (copy=False), потом
                        VolumeChanged; 0 — сразу ошибка;
          progress    — progress(done, total, phase) -> True отменяет
                        (OperationCancelled). Фазы: "copy" (только copy=True), "export".
        Память в обоих режимах — один образ (копия и есть результат); разница —
        сколько держится замок."""
        from . import imgexport
        f = imgexport.format_for(fmt=fmt, partitioned=partitioned)
        opts = self._bulk_opts(copy, batch_bytes, retries)
        vs = self._volume_size
        out, off = f.allocate(vs)
        self._bulk_read("export", lambda: (out, off, None), decrypt, progress, opts)
        f.finish(out, off, vs)
        return out

    @classmethod
    def import_image(cls, data, *, mlock=True, encryption="shake256", integrity="crc",
                     validate=True, name=None, lock_timeout=None,
                     key_source="ephemeral", password=None,
                     external_key=None, progress=None,
                     batch_bytes=None) -> "VirtualDisk":
        """Новый диск из байтов образа (.img/.img+MBR/.vhd, автодетект). Вход
        НЕДОВЕРЕННЫЙ -> вегетативная validate_tree. Образ ожидается открытым FAT32."""
        from . import imgexport
        from .fs import validate_tree
        from . import vegetative
        if isinstance(data, str):
            raise TypeError("import_image takes bytes; reading files is the host's job")
        volume = imgexport.extract_volume(bytes(data))
        geom = Fat32._parse_bpb(volume, len(volume))
        # геометрия чужого тома должна совпасть с нашей для этого размера — иначе
        # meta-регион не сойдётся; на несовпадении честно импортируем открытым томом
        our = compute_geometry(len(volume), geom.cluster_size)
        if our.count_of_clusters != geom.count_of_clusters:
            encryption, integrity = "off", "off"

        if validate:
            tmp = Fat32.open(bytearray(volume), len(volume))
            validate_tree(tmp, vegetative.Budget(vegetative.disk_limits()))

        kw = {}
        if lock_timeout is not None:
            kw["lock_timeout"] = lock_timeout
        cfg = DiskConfig(size_bytes=len(volume), cluster_size=geom.cluster_size,
                         mlock=mlock, encryption=encryption, integrity=integrity,
                         name=name, key_source=key_source, password=password,
                         external_key=external_key, **kw)
        disk = cls.create(cfg)
        try:
            # перешифрует живым ключом (если on); прогресс — фаза "load"
            disk.load_volume(volume, progress=progress, batch_bytes=batch_bytes)
        except BaseException:
            disk.destroy()
            raise
        return disk

    @classmethod
    def restore_from_snapshot(cls, blob, *, password=None, key=None, mlock=True,
                              validate=True, name=None,
                              lock_timeout=None) -> "VirtualDisk":
        """Восстановить диск из байтов снапшота. Секрет приносит хозяин: password=
        (key_source=password) или key= (external/ephemeral, 32 байта). Неверный
        секрет -> MacError/IntegrityError на валидации. Недоверенный вход проходит
        вегетативную validate_tree."""
        from . import snapshot as _snap
        from .fs import validate_tree
        from . import vegetative
        if isinstance(blob, str):
            raise TypeError("restore_from_snapshot takes bytes; reading files is the "
                            "host's job")
        blob = bytes(blob)
        hdr = _snap.parse_header(blob)
        off = _snap.SNAP_HEADER_SIZE
        meta = blob[off:off + hdr["meta_size"]]
        vol = blob[off + hdr["meta_size"]:off + hdr["meta_size"] + hdr["vol_size"]]
        master = _snap.resolve_master_for_restore(hdr, password=password, key=key)

        kw = {}
        if lock_timeout is not None:
            kw["lock_timeout"] = lock_timeout
        cfg = DiskConfig(
            size_bytes=hdr["vol_size"], cluster_size=hdr["cluster_size"], mlock=mlock,
            encryption=crypto.CIPHER_BY_ID.get(hdr["cipher_id"], "off"),
            integrity={0: "off", 1: "crc", 2: "mac"}.get(hdr["integrity"], "crc"),
            name=name, **kw)
        disk = cls.create(cfg, master_override=master, salt_override=hdr["salt"],
                          ks_override=hdr["key_source"])
        try:
            disk._blit(meta, vol)
            if validate:
                # недоверенный вход: обойти структуру под бюджетом (§13)
                validate_tree(disk._ensure_fat(),
                              vegetative.Budget(vegetative.disk_limits()))
            if disk._mac_metadata:
                disk.seal_metadata()
        except BaseException:
            disk.destroy()
            raise
        return disk

    def _blit(self, meta, vol):
        """Залить сырые META+том (восстановление) под полным эксклюзивом."""
        with self._exclusive(check=False):
            if meta:
                self._meta_view[:len(meta)] = meta
            self._volume_view[:len(vol)] = vol
            layout.bump_epoch(self._control_view)
            layout.reset_gen_hiwater(self._control_view)
            layout.write_suspect(self._control_view, layout.SUSPECT_OK)
        self._tlock.acquire(self._lock_timeout)
        try:
            self._fatfs = None
            self._lockedfs = None
        finally:
            self._tlock.release()

    def load_volume(self, data, *, progress=None, batch_bytes=None, retries=None) -> None:
        """Залить ОТКРЫТЫЙ образ тома. Если диск шифрованный/с целостностью — образ
        шифруется живым ключом.

        Длинная операция без долгого замка, всегда сходится:
          (1) под коротким срезом — копия метаданных кластеров (версии);
          (2) БЕЗ замка — шифрованный том готовится с версиями старые+1, чтобы пара
              (ключ, nonce) не повторялась;
          (3) под эксклюзивом — живые версии сравниваются со снятыми (memcmp по
              блокам); кластеры, которые успели переписать, шифруются заново с
              версией выше живой; затем memcpy тома и метаданных.
        Под замком — сравнение метаданных (24 байта на кластер) плюс перешифровка
        только изменившихся кластеров.
        progress(done, total, "load") -> True отменяет (OperationCancelled) — диск не
        меняется. Память: +1 объём тома (подготовленный образ) + 2 копии метаданных.
        retries не используется с 0.14.0 (принимается для совместимости)."""
        _copy, batch_bytes, _retries = self._bulk_opts(None, batch_bytes, retries)
        vs = self._volume_size
        if len(data) > vs:
            raise ValueError("image (%d bytes) is larger than the volume (%d)"
                             % (len(data), vs))

        def grab():
            with self._consistent(check=False):
                return bytearray(self._meta_view) if self._codec is not None else None
        meta0 = self._guarded(grab)                 # снятые версии (не меняются)

        vol = bytearray(vs)
        vol[:len(data)] = data
        meta = None
        geom = None
        codec = None
        self._tick(progress, 0, vs, "load")
        if meta0 is not None:
            meta = bytearray(meta0)                  # готовим версии здесь
            codec = self._codec.with_meta(meta)
            geom = compute_geometry(vs, self._cluster_size or 4096)
            cs = geom.cluster_size
            for a, b, c1, c2 in self._batches(geom, vs, batch_bytes):
                for c in range(c1, c2):
                    o = geom.cluster_offset(c)
                    chunk = bytes(vol[o:o + cs])
                    # писанный раньше кластер шифруется и нулями (версия +1):
                    # «версия 0» значила бы «открытые нули» и повтор nonce потом
                    if codec.get_version(c) > 0 or any(chunk):
                        vol[o:o + cs] = codec.encode(c, chunk)
                self._tick(progress, b, vs, "load")
        else:
            self._tick(progress, vs, vs, "load")

        def commit():
            with self._exclusive(check=False):
                if meta is not None:
                    self._reencode_changed(meta0, meta, vol, data, geom, codec)
                    self._meta_view[:] = meta
                self._volume_view[:vs] = vol
                layout.bump_epoch(self._control_view)
                layout.reset_gen_hiwater(self._control_view)  # том заменён -> форс-I
                layout.write_suspect(self._control_view, layout.SUSPECT_OK)
        self._guarded(commit)
        self._forget_fat()
        if self._mac_metadata:
            self.seal_metadata()

    _CMP_BLOCK = 64 * 1024     # байт метаданных на блок сравнения (кратно 24 -> ниже)

    def _reencode_changed(self, meta0, meta, vol, data, geom, codec):
        """Под эксклюзивом: кластеры, чьи живые метаданные отличаются от снятых в
        начале load_volume (их успели переписать), шифруются заново — версия выше и
        живой, и подготовленной. Остальные идут как подготовлены."""
        live = self._meta_view
        n = len(meta0)
        mpc = layout.META_PER_CLUSTER
        blk = (self._CMP_BLOCK // mpc) * mpc
        cs = geom.cluster_size
        maxc = geom.max_valid_cluster
        for off in range(0, n, blk):
            end = min(n, off + blk)
            if live[off:end] == meta0[off:end]:
                continue
            for c in range(max(2, off // mpc), min(maxc + 1, (end + mpc - 1) // mpc)):
                p = c * mpc
                if live[p:p + mpc] == meta0[p:p + mpc]:
                    continue
                live_v = struct.unpack_from("<I", live, p)[0]
                prep_v = codec.get_version(c)
                o = geom.cluster_offset(c)
                chunk = bytes(data[o:o + cs]).ljust(cs, b"\x00") if o < len(data) \
                    else bytes(cs)
                codec._set_version(c, max(live_v, prep_v))
                vol[o:o + cs] = codec.encode(c, chunk)

    # --- сессии (§8.1) ---

    def current_footprint(self) -> int:
        """Текущий след диска в байтах (занятые кластеры) — для инициализации
        кортизола сессии (§16)."""
        fat = self._ensure_fat()

        def op():
            with self._lock.read():
                free, _ = fat.read_fsinfo()
                total = fat.geom.count_of_clusters
                if free == 0xFFFFFFFF or free > total:
                    free = fat.count_free_clusters()
                return max(0, total - free) * fat.geom.cluster_size
        return self._guarded(op)

    def open(self, serotonin_mult: float = 1.0, limits=None):
        """Открыть сессию (§8.1): пачка операций под одним общим существом.
        `with disk.open() as s: s.write_file(...); s.read_file(...)`."""
        from .session import DiskSession
        return DiskSession(self, serotonin_mult, limits=limits)

    # ------------------------------------------------------------------
    #  Время жизни
    # ------------------------------------------------------------------

    def _release_views(self):
        self._control_view.release()
        self._meta_view.release()
        self._volume_view.release()

    def close(self) -> None:
        """Отцепиться от диска в этом процессе (сегмент живёт у других)."""
        if self._closed:
            return
        self._owned_at_close = self.is_server
        self._closed = True
        self._fatfs = None
        self._lockedfs = None
        self._release_views()
        if self._mlock_info.get("ok"):
            self._host.memory_unlock(self._region.buffer)
            self._mlock_info = {"ok": False, "reason": "closed"}
        for lk in [self._lock] + list(self._stripe_locks):
            lk.close()
        if self._master is not None:
            for i in range(len(self._master)):
                self._master[i] = 0           # затереть ключ в памяти процесса
        self._region.close()

    def destroy(self) -> None:
        """Владелец: пометить диск удалённым (клиенты получат VolumeGone на следующей
        операции), отцепиться, удалить сегмент и забыть замки диска. Не владелец
        (роль передана другому) -> OwnershipError, диск не трогается."""
        if self._closed:
            if not self._owned_at_close:
                raise OwnershipError("destroy(): this disk object is closed and was not "
                                     "the owner")
        else:
            for _attempt in range(self._dead_writer_retries()):
                try:
                    with self._exclusive(check=False):
                        if not self.is_server:
                            raise OwnershipError(
                                "destroy() is allowed only for the current owner of %r "
                                "(owner is %s)" % (self.name, self.owner_id()))
                        layout.mark_gone(self._control_view)
                    break
                except PreviousWriterDied:
                    continue          # замок умершего уже свободен — взять снова
            else:
                raise LockError("destroy(): writers of %r keep dying" % self.name)
            self.close()
        self._region.unlink()
        discard = getattr(self._host, "discard_rw_lock", None)
        if discard is not None:
            names = [meta_lock_name(self.name)]
            names += [stripe_lock_name(self.name, i) for i in range(len(self._stripe_locks))]
            for n in names:
                discard(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.is_server:
            self.destroy()
        else:
            self.close()
        return False
