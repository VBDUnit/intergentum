# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Директорные записи FAT32: короткие 8.3, длинные LFN (UTF-16), checksum, время.

Формат (по спецификации):
  - короткая запись 32 байта: имя 8.3, атрибут, время/дата, кластер (HI+LO), размер;
  - длинное имя (LFN) — набор записей по 32 байта, атрибут 0x0F, ПЕРЕД короткой,
    в ОБРАТНОМ порядке (первой физически идёт запись со старшим ordinal | 0x40),
    по 13 символов UTF-16LE на запись, привязка к короткой через checksum.

Парсер собирает LFN-последовательности, проверяет непрерывность ordinal и
совпадение checksum; «сироты» (битые/обрезанные LFN) отбрасываются, остаётся
короткое имя. Явного visited-set нет — на Этапе 7 сверху ляжет серотонин.
"""

import struct
from dataclasses import dataclass, field
from typing import Optional

from . import fatconst as C

# байты-маркеры первого символа короткой записи
DIR_FREE = 0x00        # свободно И дальше записей нет
DIR_DELETED = 0xE5     # запись удалена (свободна)
DIR_DOT = 0x2E         # '.' / '..'

LFN_LAST = 0x40        # флаг «последняя логически» (первая физически) LFN-запись
LFN_ORDINAL_MASK = 0x3F

# символы, допустимые в коротком имени (остальное -> '_')
_SFN_ALLOWED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789$%'-_@~`!(){}^#&")


# =====================================================================
#  Время/дата FAT
# =====================================================================

def encode_fat_datetime(y, mo, d, h=0, mi=0, s=0):
    """(date_word, time_word) для FAT. Год 1980..2107."""
    if y < 1980:
        y, mo, d = 1980, 1, 1
    date = ((y - 1980) << 9) | (mo << 5) | d
    time = (h << 11) | (mi << 5) | (s // 2)
    return date & 0xFFFF, time & 0xFFFF


def decode_fat_datetime(date_word, time_word):
    """(year, month, day, hour, minute, second)."""
    y = 1980 + ((date_word >> 9) & 0x7F)
    mo = (date_word >> 5) & 0x0F
    d = date_word & 0x1F
    h = (time_word >> 11) & 0x1F
    mi = (time_word >> 5) & 0x3F
    s = (time_word & 0x1F) * 2
    return y, mo, d, h, mi, s


def _default_datetime():
    return encode_fat_datetime(2024, 1, 1, 0, 0, 0)


# --- unix-время <-> FAT (UTC; календарь чистой арифметикой, без time/datetime) ---
#
# FAT хранит локальное время без пояса; по договорённости пишем UTC. Разрешение
# FAT: время изменения/создания — 2 секунды (у создания есть ещё сотые 0..199),
# дата доступа — только день. Диапазон 1980-01-01 .. 2107-12-31.

_FAT_MIN_UNIX = 315532800          # 1980-01-01 00:00:00 UTC
_FAT_MAX_UNIX = 4354819198         # 2107-12-31 23:59:58 UTC


def _civil_from_days(z):
    """Дни от 1970-01-01 -> (год, месяц, день). Алгоритм Говарда Хиннанта."""
    z += 719468
    era = z // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    return y + (1 if m <= 2 else 0), m, d


def _days_from_civil(y, m, d):
    """(год, месяц, день) -> дни от 1970-01-01."""
    y -= 1 if m <= 2 else 0
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def fat_stamp_from_unix(ts):
    """unix-секунды (float) -> (date_word, time_word, tenth). tenth — сотые для поля
    CrtTimeTenth (0..199: нечётная секунда + доли). Вне диапазона FAT — зажим."""
    t = float(ts)
    if not (t == t):                    # NaN
        t = _FAT_MIN_UNIX
    if t < _FAT_MIN_UNIX:
        t = _FAT_MIN_UNIX
    if t > _FAT_MAX_UNIX:
        t = _FAT_MAX_UNIX
    secs = int(t)
    centis = int((t - secs) * 100)
    days, rem = divmod(secs, 86400)
    y, mo, d = _civil_from_days(days)
    h, rem = divmod(rem, 3600)
    mi, s = divmod(rem, 60)
    date_word, time_word = encode_fat_datetime(y, mo, d, h, mi, s)
    tenth = (s % 2) * 100 + centis
    return date_word, time_word, tenth


def unix_from_fat(date_word, time_word=0, tenth=0):
    """(date_word, time_word[, tenth]) -> unix-секунды (float, UTC) или None, если
    поля даты невалидны (0 = «дата не задана» и мусор)."""
    y, mo, d, h, mi, s = decode_fat_datetime(date_word, time_word)
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        return None
    secs = _days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s
    if 0 < tenth <= 199:
        secs += tenth // 100
        return secs + (tenth % 100) / 100.0
    return float(secs)


# =====================================================================
#  Checksum короткого имени (привязка LFN)
# =====================================================================

def lfn_checksum(short11: bytes) -> int:
    """Checksum 11-байтового короткого имени (для LFN-записей).
    Алгоритм fatgen103: ротация вправо + прибавление следующего байта."""
    assert len(short11) == 11
    s = 0
    for b in short11:
        s = ((((s & 1) << 7) | (s >> 1)) + b) & 0xFF
    return s


# =====================================================================
#  Короткое имя 8.3
# =====================================================================

def _clean_sfn_part(part: str) -> str:
    out = []
    for ch in part.upper():
        b = ch.encode("ascii", "replace")
        if len(b) == 1 and b[0] in _SFN_ALLOWED:
            out.append(chr(b[0]))
        else:
            out.append("_")
    return "".join(out)


def is_valid_83(name: str) -> Optional[bytes]:
    """Если name — корректное 8.3 имя (в верхнем регистре, без потерь), вернуть
    11-байтовое представление; иначе None (значит нужен LFN)."""
    if name in (".", ".."):
        return None
    if name != name.upper():
        return None  # есть строчные -> LFN (чтобы сохранить регистр)
    if "." in name:
        base, _, ext = name.rpartition(".")
    else:
        base, ext = name, ""
    if not base or len(base) > 8 or len(ext) > 3:
        return None
    if " " in name:
        return None
    if _clean_sfn_part(base) != base or _clean_sfn_part(ext) != ext:
        return None
    return _fmt_83(base, ext)


def _fmt_83(base: str, ext: str) -> bytes:
    b = base[:8].ljust(8)
    e = ext[:3].ljust(3)
    return (b + e).encode("ascii", "replace")


def make_short_name(long_name: str, existing: set) -> bytes:
    """Сгенерировать уникальное короткое имя-алиас BASE~N.EXT для длинного имени.
    existing — множество уже занятых 11-байтовых коротких имён в этой директории."""
    s = long_name.strip()
    while s.startswith("."):
        s = s[1:]
    if "." in s:
        base, _, ext = s.rpartition(".")
    else:
        base, ext = s, ""
    base = _clean_sfn_part(base.replace(" ", "")) or "FILE"
    ext = _clean_sfn_part(ext.replace(" ", ""))[:3]
    for n in range(1, 1000000):
        tail = "~" + str(n)
        b = base[:8 - len(tail)] + tail
        cand = _fmt_83(b, ext)
        if cand not in existing:
            return cand
    raise ValueError("cannot find a unique short (8.3) alias name")


# =====================================================================
#  Кодирование записей
# =====================================================================

def encode_short_entry(short11: bytes, attr: int, first_cluster: int,
                       size: int, date_word=None, time_word=None, *,
                       crt_tenth=0, wrt_date=None, wrt_time=None,
                       acc_date=None) -> bytes:
    """Собрать 32-байтовую короткую запись. date_word/time_word — СОЗДАНИЕ;
    wrt_* — изменение, acc_date — доступ (по умолчанию = создание)."""
    if date_word is None or time_word is None:
        date_word, time_word = _default_datetime()
    if wrt_date is None or wrt_time is None:
        wrt_date, wrt_time = date_word, time_word
    if acc_date is None:
        acc_date = wrt_date
    e = bytearray(C.DIR_ENTRY_SIZE)
    e[0:11] = short11
    e[11] = attr
    e[12] = 0
    e[13] = crt_tenth & 0xFF                   # CrtTimeTenth
    struct.pack_into("<H", e, 14, time_word)   # CrtTime
    struct.pack_into("<H", e, 16, date_word)   # CrtDate
    struct.pack_into("<H", e, 18, acc_date)    # LstAccDate
    struct.pack_into("<H", e, 20, (first_cluster >> 16) & 0xFFFF)  # FstClusHI
    struct.pack_into("<H", e, 22, wrt_time)    # WrtTime
    struct.pack_into("<H", e, 24, wrt_date)    # WrtDate
    struct.pack_into("<H", e, 26, first_cluster & 0xFFFF)          # FstClusLO
    struct.pack_into("<I", e, 28, size & 0xFFFFFFFF)
    return bytes(e)


def encode_lfn_entries(long_name: str, checksum: int) -> list:
    """Список 32-байтовых LFN-записей в ФИЗИЧЕСКОМ порядке (первой — с флагом
    LFN_LAST). 13 символов UTF-16LE на запись; хвост: 0x0000 терминатор + 0xFFFF."""
    units = list(long_name.encode("utf-16-le"))
    # добиваем терминатором и padding'ом до кратности 26 байт (13 code units)
    codeunits = [units[i] | (units[i + 1] << 8) for i in range(0, len(units), 2)]
    codeunits.append(0x0000)  # терминатор
    while len(codeunits) % 13 != 0:
        codeunits.append(0xFFFF)
    n = len(codeunits) // 13

    entries = []
    for idx in range(n):
        order = idx + 1
        chunk = codeunits[idx * 13:(idx + 1) * 13]
        e = bytearray(C.DIR_ENTRY_SIZE)
        e[0] = order | (LFN_LAST if idx == n - 1 else 0)
        e[11] = C.ATTR_LONG_NAME
        e[12] = 0
        e[13] = checksum
        struct.pack_into("<H", e, 26, 0)  # FstClusLO = 0
        # раскладка 13 символов: 5 / 6 / 2
        pos = [1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30]
        for k, off in enumerate(pos):
            struct.pack_into("<H", e, off, chunk[k])
        entries.append(bytes(e))
    entries.reverse()  # физически первой идёт запись со старшим ordinal
    return entries


# =====================================================================
#  Парсинг директории
# =====================================================================

@dataclass
class DirEntry:
    name: str                 # длинное имя, если было, иначе короткое
    short11: bytes            # 11-байтовое короткое имя
    attr: int
    first_cluster: int
    size: int
    slot_index: int           # индекс первого слота (включая LFN) в директории
    slot_count: int           # сколько слотов занято (LFN + короткая)
    date_word: int = 0        # создание: дата
    time_word: int = 0        # создание: время
    crt_tenth: int = 0        # создание: сотые (0..199)
    wrt_date: int = 0         # изменение: дата
    wrt_time: int = 0         # изменение: время
    acc_date: int = 0         # доступ: дата

    def stamp(self) -> dict:
        """Все метки времени записи — для переноса при rename."""
        return {"date_word": self.date_word, "time_word": self.time_word,
                "crt_tenth": self.crt_tenth, "wrt_date": self.wrt_date,
                "wrt_time": self.wrt_time, "acc_date": self.acc_date}

    @property
    def is_dir(self) -> bool:
        return bool(self.attr & C.ATTR_DIRECTORY)

    @property
    def is_volume_label(self) -> bool:
        return bool(self.attr & C.ATTR_VOLUME_ID) and not self.is_dir


def _decode_lfn_piece(entry: bytes) -> str:
    pos = [1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30]
    units = []
    for off in pos:
        u = struct.unpack_from("<H", entry, off)[0]
        if u in (0x0000, 0xFFFF):
            break
        units.append(u)
    b = b"".join(struct.pack("<H", u) for u in units)
    return b.decode("utf-16-le", "replace")


def _short_name_to_str(short11: bytes) -> str:
    base = short11[:8].rstrip(b" ")
    ext = short11[8:11].rstrip(b" ")
    name = base.decode("ascii", "replace")
    if ext:
        name += "." + ext.decode("ascii", "replace")
    return name


def parse_directory(data: bytes):
    """Разобрать сырой буфер директории в список DirEntry.
    Собирает LFN, проверяет checksum и непрерывность ordinal; сироты отбрасывает.
    '.'/'..' и метку тома НЕ фильтрует (это делает верхний слой)."""
    entries = []
    n_slots = len(data) // C.DIR_ENTRY_SIZE
    lfn_pieces = []   # список (order, text)
    lfn_checksum_val = None
    lfn_start = None

    i = 0
    while i < n_slots:
        off = i * C.DIR_ENTRY_SIZE
        first = data[off]
        attr = data[off + 11]

        if first == DIR_FREE:
            break  # конец директории
        if first == DIR_DELETED:
            lfn_pieces = []
            lfn_start = None
            i += 1
            continue

        if attr == C.ATTR_LONG_NAME:
            order = first
            is_last = bool(order & LFN_LAST)
            ordinal = order & LFN_ORDINAL_MASK
            csum = data[off + 13]
            if is_last:
                lfn_pieces = []
                lfn_checksum_val = csum
                lfn_start = i
            if lfn_checksum_val is not None and csum == lfn_checksum_val:
                lfn_pieces.append((ordinal, _decode_lfn_piece(data[off:off + 32])))
            else:
                lfn_pieces = []  # рассинхрон checksum -> сироты
                lfn_start = None
            i += 1
            continue

        # короткая запись
        short11 = bytes(data[off:off + 11])
        long_name = None
        slot_index = i
        slot_count = 1
        if lfn_pieces and lfn_checksum_val == lfn_checksum(short11):
            # проверяем непрерывность ordinal: должны быть 1..k без дыр
            ords = sorted(p[0] for p in lfn_pieces)
            if ords == list(range(1, len(ords) + 1)):
                pieces_sorted = sorted(lfn_pieces, key=lambda p: p[0])
                long_name = "".join(t for _, t in pieces_sorted)
                slot_index = lfn_start
                slot_count = len(lfn_pieces) + 1
        # сброс накопления
        lfn_pieces = []
        lfn_checksum_val = None
        lfn_start = None

        first_cluster = (struct.unpack_from("<H", data, off + 20)[0] << 16) | \
                        struct.unpack_from("<H", data, off + 26)[0]
        size = struct.unpack_from("<I", data, off + 28)[0]
        date_word = struct.unpack_from("<H", data, off + 16)[0]
        time_word = struct.unpack_from("<H", data, off + 14)[0]
        crt_tenth = data[off + 13]
        acc_date = struct.unpack_from("<H", data, off + 18)[0]
        wrt_time = struct.unpack_from("<H", data, off + 22)[0]
        wrt_date = struct.unpack_from("<H", data, off + 24)[0]

        name = long_name if long_name is not None else _short_name_to_str(short11)
        entries.append(DirEntry(
            name=name, short11=short11, attr=attr,
            first_cluster=first_cluster, size=size,
            slot_index=slot_index, slot_count=slot_count,
            date_word=date_word, time_word=time_word, crt_tenth=crt_tenth,
            wrt_date=wrt_date, wrt_time=wrt_time, acc_date=acc_date,
        ))
        i += 1

    return entries
