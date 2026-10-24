# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Раскладка блока shared_memory.

    [ control-область (фикс., CONTROL_SIZE) ][ FAT32-том (остаток) ]

Control-область лежит ПЕРЕД образом тома и в дамп НЕ попадает: там служебное
рантайм-состояние (магия/геометрия, счётчики RW-лока, позже — метаданные ключа).
Том логически стартует со смещения VOLUME_OFFSET; вся арифметика FAT считается
относительно старта тома, а не начала shared_memory.

ВАЖНО на будущее: пер-кластерные таблицы (write-nonce, CRC, резидентность) имеют
размер ∝ числу кластеров и НЕ влезают в фиксированную control-область. Их регион
вставится между control-областью и томом на Этапе 2/5, когда будет известна
геометрия FAT. Пока (Этап 1) держим только фиксированное состояние.

CONTROL_SIZE = 4096 выбран равным странице: mlock/VirtualLock работают
постранично, а control-область удобно лочить всегда и целиком.
"""

import struct

# --- Размеры ---
CONTROL_SIZE = 4096          # ровно одна страница 4К
VOLUME_OFFSET = CONTROL_SIZE  # том начинается сразу после control-области
SECTOR_SIZE = 512            # сектор FAT32 (BPB_BytsPerSec по умолчанию)

# --- Магия/версия формата ---
MAGIC = b"VBDISK\x00\x01"    # 8 байт, отличает наш блок от чужого мусора
assert len(MAGIC) == 8
# v2 (0.12.0): живой ключ больше НЕ лежит в control-области (только отпечаток для
# проверки), счётчики RW-лока переехали в дверь хоста. Control-область — чисто
# рантайм-состояние (в дампы/снапшоты/образы/кадры не попадает), поэтому смена её
# версии не затрагивает ни один сохраняемый формат.
# v3 (0.14.0): идентификатор экземпляра диска, владелец (передаваемый), флаг «диск
# удалён». Процессы 0.13 и 0.14 на одном диске не смешиваются: версия отличается.
FORMAT_VERSION = 3

# --- Смещения полей внутри control-области ---
OFF_MAGIC = 0                # 8 байт
OFF_VERSION = 8              # u32  версия формата control-области
OFF_CONTROL_SIZE = 12        # u32  размер control-области (== CONTROL_SIZE)
OFF_VOLUME_OFFSET = 16       # u32  смещение тома
OFF_VOLUME_SIZE = 20         # u64  размер тома в байтах

# 32..44 — РЕЗЕРВ (до 0.12.0 тут жили счётчики RW-лока; теперь замки целиком
# принадлежат двери хоста, см. host.py).

# Крипто-параметры (Этап 5b) в control-области:
OFF_META_SIZE = 44           # u32  размер регона пер-кластерных метаданных (байт)
OFF_META_PER_CLUSTER = 48    # u32  байт метаданных на кластер
OFF_ENC_CIPHER = 52          # u8   id шифра живого диска (0=off)
OFF_INTEGRITY = 53           # u8   0=off, 1=crc, 2=mac (уровень 3)
OFF_CRYPTO_FLAGS = 54        # u8   резерв под флаги
OFF_LIVE_KEY = 64            # 32 байта — РЕЗЕРВ (до 0.12.0 тут лежал живой ключ)
LIVE_KEY_SIZE = 32           # размер мастер-ключа (байт)

# Уровень 2: MAC-чекпоинт над метаданными ФС (BPB/FSInfo/бэкап/FAT).
OFF_META_MAC = 96            # 32 байта — keyed-BLAKE2b тег
OFF_META_MAC_FLAG = 128      # u8   0 = не запечатано, 1 = запечатано
META_MAC_SIZE = 32

# Происхождение живого ключа (Этап ключей): соль (не секрет) + источник.
OFF_LIVE_SALT = 144          # 16 байт — соль для key_source=password (в снапшот едет)
LIVE_SALT_SIZE = 16
OFF_KEY_SOURCE = 160         # u8   0=ephemeral, 1=password, 2=external
KS_EPHEMERAL = 0
KS_PASSWORD = 1
KS_EXTERNAL = 2

# Инкрементальные снапшоты: поколение + high-water (номер макс. изменённого кластера).
# Обновляются под локом метаданных (см. Fat32._note_*).
OFF_GEN = 164                # u32 — счётчик поколений (растёт при любой правке тома)
OFF_HIWATER = 168            # u32 — максимальный номер изменённого/выделенного кластера

# «Подозрительный» том (мёртвый писатель): состояние видно ВСЕМ процессам диска.
OFF_SUSPECT = 172            # u8   0=ok, 1=pending, 2=verified, 3=damaged
OFF_SUSPECT_ERRS = 176       # u32  число ошибок последней проверки
OFF_SUSPECT_WARNS = 180      # u32  число предупреждений последней проверки
OFF_EPOCH = 184              # u32  эпоха тома: +1 при каждой ЗАМЕНЕ тома (format/load/
                             #      restore); поколение при этом сбрасывается в 1, поэтому
                             #      «том не менялся» = совпала пара (эпоха, поколение)
OFF_KEY_CHECK = 192          # 16 байт — отпечаток мастер-ключа (не ключ!), 0 = ключа нет
KEY_CHECK_SIZE = 16
OFF_STRIPED = 208            # u8   1 = Фаза B (полосатые локи)
OFF_N_STRIPES = 209          # u8   число полос данных
OFF_GONE = 210               # u8   1 = владелец удалил диск (destroy): клиенты -> VolumeGone
OFF_INSTANCE_ID = 224        # 16 байт — случайный идентификатор экземпляра диска
INSTANCE_ID_SIZE = 16
OFF_OWNER = 240              # 16 байт — метка текущего владельца (объекта VirtualDisk)
OWNER_SIZE = 16
OFF_SUSPECT_MSG = 256        # 240 байт utf-8 — краткое описание первой проблемы
SUSPECT_MSG_SIZE = 240
SUSPECT_OK = 0
SUSPECT_PENDING = 1
SUSPECT_VERIFIED = 2
SUSPECT_DAMAGED = 3

# Фаза B (Этап 8): полосатые RW-локи данных. С 0.12.0 сами замки живут в двери хоста
# (по именам "<диск>.stripe<i>"); 512..608 — РЕЗЕРВ (раньше тут были их счётчики).
N_DATA_STRIPES = 8

# Метаданные кластера: [version u32][tag 16][reserved 4] = 24 байта.
META_PER_CLUSTER = 24
META_OFF_VERSION = 0         # u32  счётчик перезаписей (nonce = cluster||version)
META_OFF_TAG = 4             # 16 байт: crc (первые 4) либо keyed-BLAKE2b (все 16)
META_TAG_SIZE = 16

# Дальше 96..CONTROL_SIZE зарезервировано.


def write_header(buf, volume_size: int, meta_size: int = 0) -> None:
    """Записать магию/геометрию в начало control-области. buf — writable memoryview."""
    struct.pack_into("<8s", buf, OFF_MAGIC, MAGIC)
    struct.pack_into("<I", buf, OFF_VERSION, FORMAT_VERSION)
    struct.pack_into("<I", buf, OFF_CONTROL_SIZE, CONTROL_SIZE)
    struct.pack_into("<I", buf, OFF_VOLUME_OFFSET, VOLUME_OFFSET)
    struct.pack_into("<Q", buf, OFF_VOLUME_SIZE, volume_size)
    struct.pack_into("<I", buf, OFF_META_SIZE, meta_size)


def write_crypto_params(buf, cipher_id: int, integrity: int, key_check: bytes,
                        meta_per_cluster: int) -> None:
    """Записать крипто-параметры и ОТПЕЧАТОК ключа (не сам ключ) в control-область.
    key_check пустой/None — ключа у диска нет."""
    buf[OFF_ENC_CIPHER] = cipher_id & 0xFF
    buf[OFF_INTEGRITY] = integrity & 0xFF
    struct.pack_into("<I", buf, OFF_META_PER_CLUSTER, meta_per_cluster)
    kc = bytes(key_check or b"")[:KEY_CHECK_SIZE].ljust(KEY_CHECK_SIZE, b"\x00")
    buf[OFF_KEY_CHECK:OFF_KEY_CHECK + KEY_CHECK_SIZE] = kc


def read_crypto_params(buf) -> dict:
    """Прочитать крипто-параметры из control-области."""
    kc = bytes(buf[OFF_KEY_CHECK:OFF_KEY_CHECK + KEY_CHECK_SIZE])
    return {
        "cipher_id": buf[OFF_ENC_CIPHER],
        "integrity": buf[OFF_INTEGRITY],
        "meta_per_cluster": struct.unpack_from("<I", buf, OFF_META_PER_CLUSTER)[0],
        "meta_size": struct.unpack_from("<I", buf, OFF_META_SIZE)[0],
        "key_check": kc if any(kc) else None,
    }


def write_lock_layout(buf, striped: bool, n_stripes: int) -> None:
    """Режим замков диска (чтобы подключившийся процесс сверил ручку)."""
    buf[OFF_STRIPED] = 1 if striped else 0
    buf[OFF_N_STRIPES] = n_stripes & 0xFF


def read_lock_layout(buf):
    """(striped: bool, n_stripes: int)."""
    return buf[OFF_STRIPED] == 1, buf[OFF_N_STRIPES]


def write_suspect(buf, state: int, errors: int = 0, warnings: int = 0,
                  message: str = "") -> None:
    """Записать состояние «подозрительного» тома (видно всем процессам)."""
    m = message.encode("utf-8", "replace")[:SUSPECT_MSG_SIZE]
    buf[OFF_SUSPECT_MSG:OFF_SUSPECT_MSG + SUSPECT_MSG_SIZE] = m.ljust(SUSPECT_MSG_SIZE, b"\x00")
    struct.pack_into("<I", buf, OFF_SUSPECT_ERRS, errors & 0xFFFFFFFF)
    struct.pack_into("<I", buf, OFF_SUSPECT_WARNS, warnings & 0xFFFFFFFF)
    buf[OFF_SUSPECT] = state & 0xFF   # последним: состояние «публикуется» после деталей


def read_suspect(buf) -> dict:
    """{"state": int, "errors": int, "warnings": int, "message": str}."""
    raw = bytes(buf[OFF_SUSPECT_MSG:OFF_SUSPECT_MSG + SUSPECT_MSG_SIZE])
    return {
        "state": buf[OFF_SUSPECT],
        "errors": struct.unpack_from("<I", buf, OFF_SUSPECT_ERRS)[0],
        "warnings": struct.unpack_from("<I", buf, OFF_SUSPECT_WARNS)[0],
        "message": raw.split(b"\x00", 1)[0].decode("utf-8", "replace"),
    }


def write_metadata_mac(buf, tag: bytes) -> None:
    """Записать MAC-чекпоинт метаданных ФС (уровень 2) и пометить как запечатано."""
    t = bytes(tag)[:META_MAC_SIZE].ljust(META_MAC_SIZE, b"\x00")
    buf[OFF_META_MAC:OFF_META_MAC + META_MAC_SIZE] = t
    buf[OFF_META_MAC_FLAG] = 1


def read_metadata_mac(buf):
    """(sealed: bool, tag: bytes) — тег MAC-чекпоинта метаданных."""
    sealed = buf[OFF_META_MAC_FLAG] == 1
    tag = bytes(buf[OFF_META_MAC:OFF_META_MAC + META_MAC_SIZE])
    return sealed, tag


def write_key_origin(buf, salt: bytes, key_source: int) -> None:
    """Записать соль (не секрет) и источник живого ключа."""
    s = bytes(salt)[:LIVE_SALT_SIZE].ljust(LIVE_SALT_SIZE, b"\x00")
    buf[OFF_LIVE_SALT:OFF_LIVE_SALT + LIVE_SALT_SIZE] = s
    buf[OFF_KEY_SOURCE] = key_source & 0xFF


def read_key_origin(buf):
    """(salt: bytes, key_source: int)."""
    salt = bytes(buf[OFF_LIVE_SALT:OFF_LIVE_SALT + LIVE_SALT_SIZE])
    return salt, buf[OFF_KEY_SOURCE]


def read_gen(buf) -> int:
    return struct.unpack_from("<I", buf, OFF_GEN)[0]


def read_hiwater(buf) -> int:
    return struct.unpack_from("<I", buf, OFF_HIWATER)[0]


def bump_gen(buf) -> None:
    """Инкремент счётчика поколений (под локом метаданных)."""
    g = (struct.unpack_from("<I", buf, OFF_GEN)[0] + 1) & 0xFFFFFFFF
    struct.pack_into("<I", buf, OFF_GEN, g)


def raise_hiwater(buf, cluster: int) -> None:
    """hiwater = max(hiwater, cluster) (под локом метаданных)."""
    cur = struct.unpack_from("<I", buf, OFF_HIWATER)[0]
    if cluster > cur:
        struct.pack_into("<I", buf, OFF_HIWATER, cluster & 0xFFFFFFFF)


def read_instance_id(buf) -> bytes:
    return bytes(buf[OFF_INSTANCE_ID:OFF_INSTANCE_ID + INSTANCE_ID_SIZE])


def write_instance_id(buf, iid: bytes) -> None:
    if len(iid) != INSTANCE_ID_SIZE:
        raise ValueError("instance id must be %d bytes" % INSTANCE_ID_SIZE)
    buf[OFF_INSTANCE_ID:OFF_INSTANCE_ID + INSTANCE_ID_SIZE] = iid


def read_owner(buf) -> bytes:
    return bytes(buf[OFF_OWNER:OFF_OWNER + OWNER_SIZE])


def write_owner(buf, token: bytes) -> None:
    """Под замком метаданных (compare-and-set делает вызывающий)."""
    if len(token) != OWNER_SIZE:
        raise ValueError("owner token must be %d bytes" % OWNER_SIZE)
    buf[OFF_OWNER:OFF_OWNER + OWNER_SIZE] = token


def is_gone(buf) -> bool:
    return buf[OFF_GONE] != 0


def mark_gone(buf) -> None:
    buf[OFF_GONE] = 1


def read_epoch(buf) -> int:
    return struct.unpack_from("<I", buf, OFF_EPOCH)[0]


def bump_epoch(buf) -> None:
    """Том заменён целиком (format/load/restore). Под эксклюзивом."""
    e = (struct.unpack_from("<I", buf, OFF_EPOCH)[0] + 1) & 0xFFFFFFFF
    struct.pack_into("<I", buf, OFF_EPOCH, e)


def read_stamp(buf):
    """(эпоха, поколение) — отпечаток состояния тома для «менялся ли он»."""
    return read_epoch(buf), read_gen(buf)


def reset_gen_hiwater(buf, gen: int = 1, hiwater: int = 0) -> None:
    """Сброс при полной заливке тома (load_volume/restore) — чтобы контексты увидели
    несовместимый прыжок и форсили I-кадр."""
    struct.pack_into("<I", buf, OFF_GEN, gen & 0xFFFFFFFF)
    struct.pack_into("<I", buf, OFF_HIWATER, hiwater & 0xFFFFFFFF)


def read_header(buf) -> dict:
    """Прочитать и проверить заголовок. Возвращает словарь геометрии.
    Кидает ValueError, если магия не совпала (не наш блок / битый)."""
    magic = struct.unpack_from("<8s", buf, OFF_MAGIC)[0]
    if magic != MAGIC:
        raise ValueError("bad control-area magic: not a vbdisk segment, or it is damaged")
    return {
        "version": struct.unpack_from("<I", buf, OFF_VERSION)[0],
        "control_size": struct.unpack_from("<I", buf, OFF_CONTROL_SIZE)[0],
        "volume_offset": struct.unpack_from("<I", buf, OFF_VOLUME_OFFSET)[0],
        "volume_size": struct.unpack_from("<Q", buf, OFF_VOLUME_SIZE)[0],
    }
