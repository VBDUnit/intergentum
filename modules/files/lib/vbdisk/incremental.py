# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Инкрементальные снапшоты — видео-модель I/P-кадров (см. INCREMENTAL_SNAPSHOTS_TZ.md).

Кадр покрывает образ `META || volume` (control-область исключена — рантайм-состояние).
Образ бьётся на блоки размером cluster_size. I-кадр — весь образ; P-кадр — только
изменившиеся блоки (дельта от предыдущего кадра). Захват берёт консистентный срез
(freeze), сравнивает с локальной копией контекста по блокам 0..hiwater.

Вегетатика §8.4: restore недоверенных кадров вооружён сам (серотонин за кадр/элемент,
разрядность заявленных чисел, границы индекса блока, кортизол на распаковку/рост,
validate_tree после сборки). Стресс — это СТРАХ: списываем и там, и тут; не суммируем
до списания; min 1; страхуемся от длинной арифметики.
"""

import struct
import zlib

from . import layout
from . import crypto
from . import vegetative
from . import dump as _dump
from .errors import FSCorruptionError, CryptoError

INC_TYPE_I = 0
INC_TYPE_P = 1
INC_FLAG_COMPRESSED = 1

# Версия протокола кадра. Живёт в СТАБИЛЬНОМ конверте (см. ниже) — при смене версии
# будущий парсер сперва читает конверт (префикс-magic + версию) и уже по ней решает,
# как разбирать остальное, а не спотыкается о переехавшие поля.
INC_VERSION = 1

# Оболочка кадра (обрамление, чтобы не охуеть при смене версии/повреждении):
#   [ префикс-magic u32 = 19920905 ][ версия u32 ] ...тело кадра... [ суффикс-magic u32 ]
# Префикс — дата 1992-09-05 (YYYYMMDD). Суффикс — те же байты задом (05 09 19 92) как
# int 0x05091992. Обе границы фиксированы во ВСЕХ версиях протокола.
INC_PREFIX_MAGIC = 19920905
INC_SUFFIX_MAGIC = 0x05091992

_INC_ENV = "<II"                       # префикс-magic, версия — СТАБИЛЬНО во всех версиях
_INC_ENV_SIZE = struct.calcsize(_INC_ENV)      # 8
# Инвариантная часть заголовка v1 (после конверта):
#   type flags rsv rsv0 | cs meta vol gen prev nelem bodylen | cipher integ ks rsv2 salt16
_INC_HDR = "<BBBB" + "IIIIIII" + "BBBB16s"
_INC_HDR_SIZE = struct.calcsize(_INC_HDR)
_INC_SUFFIX = "<I"
_INC_SUFFIX_SIZE = struct.calcsize(_INC_SUFFIX)  # 4

_BODY_OFFSET = _INC_ENV_SIZE + _INC_HDR_SIZE     # где начинается тело
INC_HEADER_SIZE = _BODY_OFFSET                    # фикс. оверхед до тела


def _stress_number(budget, n):
    """§8.4 п.5: перед работой с заявленным числом n списать за его разрядность."""
    bl = int(n).bit_length()
    budget.stress(max(bl - 32, 0) ** 2)


def _pack(ftype, flags, cs, meta_size, vol_size, gen, prev_gen, n_elem,
          cipher_id, integrity, ks, salt, body):
    env = struct.pack(_INC_ENV, INC_PREFIX_MAGIC, INC_VERSION)
    hdr = struct.pack(_INC_HDR, ftype, flags, 0, 0,
                      cs, meta_size, vol_size, gen, prev_gen, n_elem, len(body),
                      cipher_id, integrity, ks, 0,
                      bytes(salt)[:16].ljust(16, b"\x00"))
    suffix = struct.pack(_INC_SUFFIX, INC_SUFFIX_MAGIC)
    return env + hdr + body + suffix


def parse_frame_header(blob) -> dict:
    if len(blob) < _BODY_OFFSET + _INC_SUFFIX_SIZE:
        raise FSCorruptionError("frame is truncated (no envelope/header)")
    prefix, ver = struct.unpack_from(_INC_ENV, blob, 0)
    if prefix != INC_PREFIX_MAGIC:
        raise FSCorruptionError("not a vbdisk frame (prefix magic mismatch)")
    if ver != INC_VERSION:
        raise FSCorruptionError("unsupported frame version: %d (expected %d)"
                                % (ver, INC_VERSION))
    (ftype, flags, _r1, _r2, cs, meta_size, vol_size, gen, prev_gen,
     n_elem, body_len, cipher_id, integrity, ks, _r3, salt) = \
        struct.unpack_from(_INC_HDR, blob, _INC_ENV_SIZE)
    if ftype not in (INC_TYPE_I, INC_TYPE_P):
        raise FSCorruptionError("unknown frame type: %d" % ftype)
    total = _BODY_OFFSET + body_len + _INC_SUFFIX_SIZE
    if len(blob) < total:
        raise FSCorruptionError("frame is truncated (body/suffix shorter than declared)")
    (suffix,) = struct.unpack_from(_INC_SUFFIX, blob, _BODY_OFFSET + body_len)
    if suffix != INC_SUFFIX_MAGIC:
        raise FSCorruptionError("suffix magic mismatch (frame damaged or truncated)")
    return {"version": ver, "type": ftype, "flags": flags, "cluster_size": cs,
            "meta_size": meta_size, "vol_size": vol_size, "gen": gen, "prev_gen": prev_gen,
            "n_elem": n_elem, "body_len": body_len, "cipher_id": cipher_id,
            "integrity": integrity, "key_source": ks, "salt": salt}


def _body(blob, hdr):
    return blob[_BODY_OFFSET:_BODY_OFFSET + hdr["body_len"]]


def _decode_body(blob, hdr, budget, expect_len):
    """Достать тело кадра, при сжатии — распаковать ПОД КОРТИЗОЛОМ (зип-бомба §8.4)."""
    raw = _body(blob, hdr)
    if hdr["flags"] & INC_FLAG_COMPRESSED:
        _stress_number(budget, expect_len)
        return _dump._zlib_decompress_bounded(bytes(raw), expect_len, budget=budget)
    return bytes(raw)


# =====================================================================
#  Контекст захвата
# =====================================================================

class CaptureContext:
    """Ведёт свою дельта-цепочку. Отдаёт кадры как байты; хранение — забота хоста."""

    def __init__(self, disk, keyframe_interval=10, compress_i=True, compress_p=False):
        fat = disk._ensure_fat()
        self._disk = disk
        self._ki = max(1, int(keyframe_interval))
        self._ci = bool(compress_i)
        self._cp = bool(compress_p)
        g = fat.geom
        self._cs = g.cluster_size
        self._meta_size = disk._region.meta_size
        self._vol_size = disk._volume_size
        self._n_blocks = -(-(self._meta_size + self._vol_size) // self._cs)
        self._padded = self._n_blocks * self._cs
        self._base = None      # bytearray(padded) — последний снятый образ
        self._gen = None       # поколение последнего кадра
        self._p_count = 0      # P подряд с последнего I
        # состояние контекста меняется на каждом захвате: потоки — по очереди
        self._tlock = disk._host.make_thread_lock()

    def _serial(self, fn):
        """Один захват за раз (замок двери) + мёртвый писатель -> VolumeSuspect."""
        d = self._disk
        self._tlock.acquire(d._lock_timeout)
        try:
            return d._guarded(fn)
        finally:
            self._tlock.release()

    # --- снятие консистентного образа META||volume + gen/hiwater ---

    def _snap_image(self):
        d = self._disk
        with d._snapshot_freeze():
            gen = layout.read_gen(d._control_view)
            hiwater = layout.read_hiwater(d._control_view)
            meta = bytes(d._meta_view)
            vol = bytes(d._volume_view)
        image = bytearray(self._padded)
        image[:self._meta_size] = meta
        image[self._meta_size:self._meta_size + self._vol_size] = vol
        return image, gen, hiwater

    def _crypto_params(self):
        p = layout.read_crypto_params(self._disk._control_view)
        salt, ks = layout.read_key_origin(self._disk._control_view)
        return p["cipher_id"], p["integrity"], ks, salt

    # --- публичные методы ---

    def capture_i(self):
        """Принудительно снять I-кадр (полный слепок), всегда."""
        return self._serial(self._capture_i)

    def capture_p_or_i(self):
        """Снять P по возможности, иначе I (первый вызов / подмена тома / дельта толще
        слепка / достигнут keyframe_interval)."""
        return self._serial(self._capture_p_or_i)

    def _capture_i(self):
        image, gen, _ = self._snap_image()
        return self._emit_i(image, gen)

    def _capture_p_or_i(self):
        if self._base is None:
            return self._capture_i()
        image, gen, hiwater = self._snap_image()
        if gen == self._gen:
            # изменений нет -> вырожденный P; base/счётчик не двигаем
            cid, integ, ks, salt = self._crypto_params()
            return _pack(INC_TYPE_P, 0, self._cs, self._meta_size, self._vol_size,
                         gen, self._gen, 0, cid, integ, ks, salt, b"")
        if gen < self._gen:
            return self._emit_i(image, gen)   # прыжок назад (том заменён) -> I
        changed = self._diff(image, hiwater)
        # правило (б) интервал ключевых ИЛИ (а) дельта слишком велика (>=50% блоков —
        # смысла в дельте в пол-образа нет против сжимаемого I)
        if self._p_count + 1 > self._ki or len(changed) * 2 >= self._n_blocks:
            return self._emit_i(image, gen)
        return self._emit_p(image, gen, changed)

    # --- формирование кадров ---

    def _emit_i(self, image, gen):
        self._base = image
        self._gen = gen
        self._p_count = 0
        body = bytes(image)
        flags = 0
        if self._ci:
            body = zlib.compress(body)
            flags |= INC_FLAG_COMPRESSED
        cid, integ, ks, salt = self._crypto_params()
        return _pack(INC_TYPE_I, flags, self._cs, self._meta_size, self._vol_size,
                     gen, 0, 0, cid, integ, ks, salt, body)

    def _emit_p(self, image, gen, changed):
        prev = self._gen
        self._base = image
        self._gen = gen
        self._p_count += 1
        body = b"".join(struct.pack("<I", idx) + blk for idx, blk in changed)
        flags = 0
        if self._cp:
            body = zlib.compress(body)
            flags |= INC_FLAG_COMPRESSED
        cid, integ, ks, salt = self._crypto_params()
        return _pack(INC_TYPE_P, flags, self._cs, self._meta_size, self._vol_size,
                     gen, prev, len(changed), cid, integ, ks, salt, body)

    # --- дифф по блокам 0..hiwater (само-вооружён §8.4) ---

    def _diff(self, image, hiwater):
        cs = self._cs
        # _fatfs мог быть сброшен (load_volume/restore) — открыть заново, вне замков
        g = self._disk._ensure_fat().geom
        budget = vegetative.Budget(vegetative.live_limits(self._padded))
        budget.stress(1)                         # §1: min-1 за операцию диффа
        # §8.4: hiwater из shm может быть побит -> зажать в границы
        _stress_number(budget, hiwater)
        maxc = g.max_valid_cluster
        if hiwater > maxc:
            hiwater = maxc
        # диапазон: META + reserved всегда; данные — до hiwater
        end = self._meta_size + g.first_data_sector * g.bytes_per_sector
        if hiwater >= 2:
            end = max(end, self._meta_size + g.cluster_offset(hiwater) + cs)
        end = min(end, self._padded)
        end_block = -(-end // cs)
        # §22: диапазон скана ИЗВЕСТЕН заранее -> списать его вес ДО цикла грубой
        # прикидкой (батчами), а сам memcmp-цикл гнать без покапельных проверок.
        _stress_number(budget, end_block)
        budget.stress(end_block // 4096 + 1)     # грубый вес скана
        base = self._base
        changed = []
        for idx in range(end_block):
            o = idx * cs
            if image[o:o + cs] != base[o:o + cs]:  # memcmp, без стресса внутри (§22)
                changed.append((idx, bytes(image[o:o + cs])))
        return changed


# =====================================================================
#  Восстановление (одной операцией) — вооружено для недоверенного входа §8.4
# =====================================================================

def restore_frames(i_frame, p_frames, *, password=None, key=None, mlock=True,
                   validate=True, name=None, lock_timeout=None):
    from .disk import VirtualDisk
    from .config import DiskConfig
    from .fs import validate_tree

    budget = vegetative.Budget(vegetative.disk_limits())
    budget.stress(1)                            # §1: min-1 за саму операцию «тебя попросили»

    ih = parse_frame_header(bytes(i_frame))
    if ih["type"] != INC_TYPE_I:
        raise FSCorruptionError("the first frame must be an I-frame")
    cs = ih["cluster_size"]
    meta_size = ih["meta_size"]
    vol_size = ih["vol_size"]
    if cs <= 0 or vol_size <= 0:
        raise FSCorruptionError("I-frame has invalid sizes")
    _stress_number(budget, meta_size)
    _stress_number(budget, vol_size)
    n_blocks = -(-(meta_size + vol_size) // cs)
    padded = n_blocks * cs

    # --- собрать образ: I -> накат P ---
    budget.charge(padded)                       # кортизол на образ ДО роста
    try:
        image = bytearray(_decode_body(bytes(i_frame), ih, budget, padded))
        if len(image) < padded:
            image.extend(b"\x00" * (padded - len(image)))
        elif len(image) > padded:
            raise FSCorruptionError("I-frame body is larger than the declared image")

        prev_gen = ih["gen"]
        for pf in p_frames:
            budget.stress(1)                    # серотонин за КАЖДЫЙ кадр (§8.4)
            pf = bytes(pf)
            ph = parse_frame_header(pf)
            if ph["cluster_size"] != cs or ph["meta_size"] != meta_size \
                    or ph["vol_size"] != vol_size:
                raise FSCorruptionError("frame is incompatible with the I-frame (different geometry)")
            if ph["type"] == INC_TYPE_I:
                # промежуточный ключевой кадр (форс-I) -> новая база
                newimg = _decode_body(pf, ph, budget, padded)
                if len(newimg) > padded:
                    raise FSCorruptionError("intermediate I-frame body is larger than the image")
                image[:len(newimg)] = newimg
                if len(newimg) < padded:
                    image[len(newimg):] = b"\x00" * (padded - len(newimg))
                prev_gen = ph["gen"]
                continue
            if ph["prev_gen"] != prev_gen:      # стыковка дельта-цепочки
                raise FSCorruptionError("frame chain is broken: prev_gen=%d != %d"
                                        % (ph["prev_gen"], prev_gen))
            _apply_p(image, pf, ph, budget, cs, n_blocks)
            prev_gen = ph["gen"]

        meta = bytes(image[:meta_size])
        vol = bytes(image[meta_size:meta_size + vol_size])
    finally:
        budget.release(padded)

    # --- собрать диск из meta+vol (ключ приносит хост) ---
    master = _resolve_master(ih, password, key)
    kw = {}
    if lock_timeout is not None:
        kw["lock_timeout"] = lock_timeout
    cfg = DiskConfig(
        size_bytes=vol_size, cluster_size=cs, mlock=mlock,
        encryption=crypto.CIPHER_BY_ID.get(ih["cipher_id"], "off"),
        integrity={0: "off", 1: "crc", 2: "mac"}.get(ih["integrity"], "crc"),
        name=name, **kw)
    disk = VirtualDisk.create(cfg, master_override=master,
                              salt_override=ih["salt"], ks_override=ih["key_source"])
    try:
        disk._blit(meta, vol)
        if validate:
            validate_tree(disk._ensure_fat(),
                          vegetative.Budget(vegetative.disk_limits()))
        if disk._mac_metadata:
            disk.seal_metadata()
    except BaseException:
        disk.destroy()
        raise
    return disk


def _apply_p(image, pf, ph, budget, cs, n_blocks):
    n = ph["n_elem"]
    _stress_number(budget, n)                   # §8.4: заявленное число элементов
    if n > n_blocks:
        raise FSCorruptionError("P-frame has more elements (%d) than blocks (%d)" % (n, n_blocks))
    body = _decode_body(pf, ph, budget, n * (4 + cs))
    if len(body) != n * (4 + cs):
        raise FSCorruptionError("P-frame body does not match its element count")
    # §22: n известно и ограничено n_blocks -> вес списываем ДО цикла, а сам цикл
    # гоним без покапельного стресса; проверка границ индекса (корректность) остаётся.
    budget.stress(n // 4096 + 1)
    pos = 0
    for _ in range(n):
        idx = struct.unpack_from("<I", body, pos)[0]
        if not (0 <= idx < n_blocks):           # граница (§25) — на каждый элемент
            raise FSCorruptionError("P-frame block index %d is outside [0,%d)" % (idx, n_blocks))
        blk = body[pos + 4:pos + 4 + cs]
        image[idx * cs:(idx + 1) * cs] = blk
        pos += 4 + cs


def _resolve_master(ih, password, key):
    """Воспроизвести мастер-ключ (как в снапшотах): ключа в кадре нет, только соль."""
    from . import snapshot as _snap
    fake_hdr = {"cipher_id": ih["cipher_id"], "integrity": ih["integrity"],
                "key_source": ih["key_source"], "salt": ih["salt"]}
    return _snap.resolve_master_for_restore(fake_hdr, password=password, key=key)
