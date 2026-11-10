# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строгий разборщик DER (X.690): TLV, длины, INTEGER, OID, BIT STRING, время.

Строгость: только определённая длина в минимальной форме, канонические INTEGER и BOOLEAN,
никаких лишних байт. Нарушение — DERError.
"""

__all__ = ['DERError', 'DERReader', 'TLV', 'CLASS_UNIVERSAL', 'CLASS_CONTEXT', 'days_from_civil',
           'TAG_INTEGER', 'TAG_BIT_STRING', 'TAG_OCTET_STRING', 'TAG_NULL', 'TAG_OID', 'TAG_SEQUENCE', 'TAG_SET',
           'TAG_BOOLEAN', 'TAG_UTCTIME', 'TAG_GENTIME']

CLASS_UNIVERSAL = 0
CLASS_APPLICATION = 1
CLASS_CONTEXT = 2
CLASS_PRIVATE = 3

TAG_BOOLEAN = 1
TAG_INTEGER = 2
TAG_BIT_STRING = 3
TAG_OCTET_STRING = 4
TAG_NULL = 5
TAG_OID = 6
TAG_UTF8 = 12
TAG_SEQUENCE = 16
TAG_SET = 17
TAG_PRINTABLE = 19
TAG_T61 = 20
TAG_IA5 = 22
TAG_UTCTIME = 23
TAG_GENTIME = 24
TAG_UNIVERSAL_STR = 28
TAG_BMP = 30


class DERError(ValueError):
    """Нарушение DER."""


class TLV:
    __slots__ = ('cls', 'constructed', 'tag', 'content', 'raw')

    def __init__(self, cls, constructed, tag, content, raw):
        self.cls, self.constructed, self.tag, self.content, self.raw = cls, constructed, tag, content, raw

    def is_universal(self, tag):
        return self.cls == CLASS_UNIVERSAL and self.tag == tag

    def is_context(self, tag):
        return self.cls == CLASS_CONTEXT and self.tag == tag

    def reader(self):
        if not self.constructed:
            raise DERError('ожидался составной элемент')
        return DERReader(self.content)


def days_from_civil(y: int, m: int, d: int) -> int:
    """Дней от 1970-01-01 до даты григорианского календаря."""
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


_DAYS_IN_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


class DERReader:
    __slots__ = ('data', 'pos', 'end_pos')

    def __init__(self, data: bytes, pos: int = 0, end: int | None = None):
        self.data = bytes(data) if not isinstance(data, bytes) else data
        self.pos = pos
        self.end_pos = len(self.data) if end is None else end

    def at_end(self) -> bool:
        return self.pos >= self.end_pos

    def end(self):
        if self.pos != self.end_pos:
            raise DERError(f'лишние байты: {self.end_pos - self.pos}')

    def _byte(self):
        if self.pos >= self.end_pos:
            raise DERError('данные оборваны')
        b = self.data[self.pos]
        self.pos += 1
        return b

    def peek(self):
        """(класс, составной, номер тега) следующего элемента, без чтения; None — конец."""
        if self.at_end():
            return None
        save = self.pos
        try:
            return self._read_tag()
        finally:
            self.pos = save

    def _read_tag(self):
        b = self._byte()
        cls = b >> 6
        constructed = bool(b & 0x20)
        tag = b & 0x1F
        if tag == 0x1F:
            tag = 0
            first = True
            while True:
                c = self._byte()
                if first and c == 0x80:
                    raise DERError('номер тега с лишним нулём')
                first = False
                tag = (tag << 7) | (c & 0x7F)
                if not c & 0x80:
                    break
                if tag > 1 << 28:
                    raise DERError('номер тега слишком велик')
            if tag < 31:
                raise DERError('длинная форма для малого номера тега')
        return cls, constructed, tag

    def read(self) -> TLV:
        start = self.pos
        cls, constructed, tag = self._read_tag()
        b = self._byte()
        if b < 0x80:
            length = b
        elif b == 0x80:
            raise DERError('неопределённая длина запрещена в DER')
        else:
            nb = b & 0x7F
            if nb > 4:
                raise DERError('длина слишком велика')
            length = 0
            for i in range(nb):
                c = self._byte()
                if i == 0 and c == 0:
                    raise DERError('длина с лишним нулём')
                length = (length << 8) | c
            if length < 0x80:
                raise DERError('длинная форма длины для малого значения')
        if self.pos + length > self.end_pos:
            raise DERError(f'длина {length} выходит за пределы данных')
        content = self.data[self.pos:self.pos + length]
        self.pos += length
        return TLV(cls, constructed, tag, content, self.data[start:self.pos])

    def read_expect(self, tag: int, cls: int = CLASS_UNIVERSAL, constructed: bool | None = None) -> TLV:
        t = self.read()
        if t.cls != cls or t.tag != tag:
            raise DERError(f'ожидался тег {cls}:{tag}, пришёл {t.cls}:{t.tag}')
        if constructed is not None and t.constructed != constructed:
            raise DERError(f'тег {tag}: неверная форма (составной/простой)')
        return t

    def read_sequence(self) -> 'DERReader':
        return DERReader(self.read_expect(TAG_SEQUENCE, constructed=True).content)

    def read_set(self) -> 'DERReader':
        return DERReader(self.read_expect(TAG_SET, constructed=True).content)

    def read_integer(self) -> int:
        c = self.read_expect(TAG_INTEGER, constructed=False).content
        return decode_integer(c)

    def read_boolean(self) -> bool:
        c = self.read_expect(TAG_BOOLEAN, constructed=False).content
        if c == b'\x00':
            return False
        if c == b'\xff':
            return True
        raise DERError('BOOLEAN не в каноническом виде')

    def read_null(self):
        c = self.read_expect(TAG_NULL, constructed=False).content
        if c:
            raise DERError('NULL с содержимым')

    def read_oid(self) -> str:
        return decode_oid(self.read_expect(TAG_OID, constructed=False).content)

    def read_octet_string(self) -> bytes:
        return self.read_expect(TAG_OCTET_STRING, constructed=False).content

    def read_bit_string(self):
        """(число неиспользуемых бит, байты)."""
        return decode_bit_string(self.read_expect(TAG_BIT_STRING, constructed=False).content)

    def read_optional_context(self, tag: int, constructed: bool | None = None):
        p = self.peek()
        if p is not None and p[0] == CLASS_CONTEXT and p[2] == tag:
            t = self.read()
            if constructed is not None and t.constructed != constructed:
                raise DERError(f'[{tag}]: неверная форма')
            return t
        return None

    def read_time(self) -> int:
        t = self.read()
        if t.cls != CLASS_UNIVERSAL or t.tag not in (TAG_UTCTIME, TAG_GENTIME) or t.constructed:
            raise DERError('ожидалось время (UTCTime или GeneralizedTime)')
        return decode_time(t.tag, t.content)


def decode_integer(c: bytes) -> int:
    if not c:
        raise DERError('пустой INTEGER')
    if len(c) > 1 and ((c[0] == 0 and not c[1] & 0x80) or (c[0] == 0xFF and c[1] & 0x80)):
        raise DERError('INTEGER не в минимальной форме')
    return int.from_bytes(c, 'big', signed=True)


def decode_oid(c: bytes) -> str:
    if not c:
        raise DERError('пустой OID')
    arcs = []
    v = 0
    started = False
    for b in c:
        if not started and b == 0x80:
            raise DERError('OID с лишним нулём')
        started = True
        v = (v << 7) | (b & 0x7F)
        if not b & 0x80:
            arcs.append(v)
            v = 0
            started = False
    if started:
        raise DERError('OID оборван')
    first = arcs[0]
    if first < 40:
        head = [0, first]
    elif first < 80:
        head = [1, first - 40]
    else:
        head = [2, first - 80]
    return '.'.join(str(x) for x in head + arcs[1:])


def decode_bit_string(c: bytes):
    if not c:
        raise DERError('пустая BIT STRING')
    unused = c[0]
    if unused > 7 or (unused and len(c) == 1):
        raise DERError('BIT STRING: неверное число неиспользуемых бит')
    if unused and c[-1] & ((1 << unused) - 1):
        raise DERError('BIT STRING: неиспользуемые биты не нулевые')
    return unused, c[1:]


def decode_time(tag: int, c: bytes) -> int:
    """Секунды эпохи UTC. Форматы — только как требует RFC 5280 §4.1.2.5: ...Z, без долей секунды."""
    try:
        s = c.decode('ascii')
    except UnicodeDecodeError:
        raise DERError('время: не ASCII') from None
    if tag == TAG_UTCTIME:
        if len(s) != 13 or s[-1] != 'Z' or not s[:12].isdigit():
            raise DERError(f'UTCTime в неверном формате: {s!r}')
        yy = int(s[0:2])
        year = 1900 + yy if yy >= 50 else 2000 + yy
        rest = s[2:12]
    else:
        if len(s) != 15 or s[-1] != 'Z' or not s[:14].isdigit():
            raise DERError(f'GeneralizedTime в неверном формате: {s!r}')
        year = int(s[0:4])
        rest = s[4:14]
    mon, day, hh, mm, ss = (int(rest[i:i + 2]) for i in range(0, 10, 2))
    if not (1 <= mon <= 12 and 1 <= day <= _DAYS_IN_MONTH[mon - 1] and hh < 24 and mm < 60 and ss < 60):
        raise DERError(f'время вне диапазона: {s!r}')
    if mon == 2 and day == 29 and not (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)):
        raise DERError(f'29 февраля в невисокосный год: {s!r}')
    return days_from_civil(year, mon, day) * 86400 + hh * 3600 + mm * 60 + ss
