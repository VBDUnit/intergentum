# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.dostime — время файлов в заголовках архивов.

DOS-время (ZIP, RAR 3.x): два 16-битных поля без часового пояса.
  дата: биты 15-9 — год от 1980, 8-5 — месяц, 4-0 — день;
  время: биты 15-11 — часы, 10-5 — минуты, 4-0 — секунды / 2.
Пояс в формате не записан, поэтому время читается и пишется как UTC: так
результат не зависит от машины. FILETIME (7z): сотни наносекунд от 1601-01-01.

Перевод дат — пролептический григорианский календарь, чистая арифметика над
днями от 1970-01-01, без обращения к часам системы.
"""

_DAY = 86400
_FILETIME_EPOCH = 11644473600          # секунд от 1601-01-01 до 1970-01-01


def days_from_civil(y, m, d):
    """Число дней от 1970-01-01 до даты y-m-d."""
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    mp = (m + 9) % 12
    doy = (153 * mp + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def civil_from_days(z):
    """Дата (y, m, d) по числу дней от 1970-01-01."""
    z += 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    return y + (m <= 2), m, d


def dos_to_unix(dos_date, dos_time):
    """DOS-дата и DOS-время → секунды unix (UTC). Пустая или невозможная дата → 0."""
    y = 1980 + (dos_date >> 9)
    m = (dos_date >> 5) & 0x0F
    d = dos_date & 0x1F
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return 0
    hh = dos_time >> 11
    mi = (dos_time >> 5) & 0x3F
    ss = (dos_time & 0x1F) * 2
    return days_from_civil(y, m, d) * _DAY + hh * 3600 + mi * 60 + ss


def unix_to_dos(ts):
    """Секунды unix (UTC) → (DOS-дата, DOS-время). DOS-время охватывает
    1980–2107 и хранит секунды с шагом 2: раньше — 1980-01-01, позже — конец
    2107 года, нечётная секунда округляется вниз."""
    ts = int(ts)
    lo = days_from_civil(1980, 1, 1) * _DAY
    hi = days_from_civil(2107, 12, 31) * _DAY + 86398
    if ts < lo:
        ts = lo
    elif ts > hi:
        ts = hi
    days, rem = divmod(ts, _DAY)
    y, m, d = civil_from_days(days)
    hh, rem = divmod(rem, 3600)
    mi, ss = divmod(rem, 60)
    return ((y - 1980) << 9) | (m << 5) | d, (hh << 11) | (mi << 5) | (ss // 2)


def dos_packed_to_unix(v):
    """DOS-время одним 32-битным числом (RAR 3.x: время в младших 16 битах,
    дата — в старших)."""
    return dos_to_unix((v >> 16) & 0xFFFF, v & 0xFFFF)


def filetime_to_unix(ft):
    """FILETIME (сотни наносекунд от 1601) → секунды unix. До 1970 → 0."""
    s = ft // 10_000_000 - _FILETIME_EPOCH
    return s if s > 0 else 0
