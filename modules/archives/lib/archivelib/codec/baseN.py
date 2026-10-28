# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.baseN — base16/32/32hex/64/85 и Ascii85, написанные заново.

Зачем в архивной библиотеке: блоб в base64/base85 почти всегда идёт в паре со
сжатием (`gzip.decompress(b85decode(s))`), и держать кодек рядом с
распаковщиком удобнее. Сигнатуры повторяют модули base64 и binascii
стандартной библиотеки, потому что их пишут по памяти.

Своя реализация, а не обёртка над base64 из stdlib: чужой b64decode развернул
бы мегабайт до того, как организм что-либо спишет.

Стандарты: RFC 4648 (base16/32/32hex/64), RFC 1924 (base85), спецификация
Ascii85 (Adobe).

Защита. Кодек — удобная мишень: вход целиком под контролем врага, работа
пропорциональна длине, декодирование расширяет данные. Поэтому:
  * заряд до работы — длина входа известна заранее;
  * длина сперва оплачивается по числу бит, потом используется в арифметике;
  * кортизол — по ожидаемому размеру результата, посчитанному из длины входа,
    до выделения буфера;
  * validate=False отбрасывает чужие символы — это проход по всему входу,
    поэтому заряд по длине входа, а не по остатку;
  * wrapcol у a85encode растит выход сверх обычного и заряжается отдельно.

Калибровка: типично — data-URI картинка или JSON-блоб, сотни КБ; тяжело, но
честно — вложение письма 25 МБ; в десять раз больше (около 250 МБ входа)
обязано ощутимо кусаться. Цена: длина входа серотонина за проход и четверть
длины выхода за построение (25 МБ — около 10% базы, 250 МБ выжигают её целиком).
Коэффициенты роста: b16 ×2, b32 ×1.6, b64 ×1.33, b85 ×1.25.
"""

from ..exceptions import ArchiveError
from ..veg import own_creature


class DecodeError(ArchiveError):
    """Битая кодировка: символ вне алфавита, длина, набивка, обрамление.

    В отличие от stdlib (`binascii.Error: Invalid base64-encoded string`)
    называет ПОЗИЦИЮ и что именно не так."""

    def __init__(self, message, position=None, kind=None):
        self.position = position
        self.kind = kind
        if position is not None:
            message = "{0} (position {1})".format(message, position)
        super().__init__(message)


# ── алфавиты (RFC 4648 / RFC 1924 / Ascii85) ─────────────────────────────────

_B64_STD = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_B64_URL = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_B32_STD = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_B32_HEX = b"0123456789ABCDEFGHIJKLMNOPQRSTUV"
_B16_STD = b"0123456789ABCDEF"
# RFC 1924, 85 символов
_B85_STD = (b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            b"abcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~")
# Ascii85: '!'(33) .. 'u'(117)
_A85_START = 33

_PAD = ord("=")


def _rev(alphabet):
    table = [-1] * 256
    for i, ch in enumerate(alphabet):
        table[ch] = i
    return table


_R_B64_STD = _rev(_B64_STD)
_R_B64_URL = _rev(_B64_URL)
_R_B32_STD = _rev(_B32_STD)
_R_B32_HEX = _rev(_B32_HEX)
_R_B16_STD = _rev(_B16_STD)
_R_B85_STD = _rev(_B85_STD)


# ── вход/выход ───────────────────────────────────────────────────────────────

def _as_bytes(data, what="input"):
    """Принять bytes или str (str — только ASCII, как в stdlib)."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    if isinstance(data, str):
        try:
            return data.encode("ascii")
        except UnicodeEncodeError as e:
            raise DecodeError(
                "{0}: string contains a non-ASCII character".format(what),
                position=e.start, kind="non-ascii")
    raise TypeError("{0}: expected bytes or str, got {1}".format(
        what, type(data).__name__))


# ── вегетативка ──────────────────────────────────────────────────────────────

# Порог гейта по битам длины: 2^24 = 16 МБ. Ниже — молчим, выше — квадрат
# превышения: платим за оценку до арифметики над самой величиной.
_LEN_BITS_FREE = 24


def _charge(creature, in_len, out_len, op):
    """Заряд ПЕРЕД работой. Списал-чек, списал-чек — без суммирования.

    in_len  — длина входа (проход по нему обязателен даже при validate=False);
    out_len — ОЖИДАЕМЫЙ размер результата, посчитанный из in_len.
    Кортизол берётся под out_len ДО выделения буфера; отпускать обязан вызывающий
    через `_release`. Возвращает организм, против которого заряжено: без
    переданного — свой (слой вооружён сам).
    """
    creature = own_creature(creature)
    # пол-в-единицу — платим за сам факт обращения, даже за пустой вход
    creature.stress(1, op)
    # гейт по БИТАМ длины прежде арифметики над длиной
    bits = int(in_len).bit_length()
    if bits > _LEN_BITS_FREE:
        over = bits - _LEN_BITS_FREE
        creature.stress(over * over, op + "-len-bits")
    # собственный вес работы. Два разных страха — списал-чек, списал-чек,
    # без суммирования:
    #   1) проход по ВСЕМУ входу (при validate=False фильтрация тоже его проходит);
    creature.stress(in_len, op + "-scan")
    #   2) построение результата. Отдельная величина, потому что параметры вроде
    #      wrapcol растят выход СВЕРХ обычного коэффициента: wrapcol=1 даёт по
    #      переводу строки на символ, и это обязано стоить дороже.
    creature.stress(out_len >> 2, op + "-build")
    # кортизол по ожидаемому результату ДО выделения буфера
    if out_len > 0:
        creature.charge(out_len, op + "-buf")
    return creature


def _release(creature, out_len, op):
    """Отпустить кортизол после того, как буфер отдан наружу."""
    if out_len > 0:
        creature.release(out_len)


# ── base64 (RFC 4648, разд. 4) ──────────────────────────────────────────────

def _b64_encode_raw(data, alphabet, creature, op):
    n = len(data)
    out_len = ((n + 2) // 3) * 4
    creature = _charge(creature, n, out_len, op)
    try:
        out = bytearray(out_len)
        o = 0
        i = 0
        full = n - (n % 3)
        while i < full:
            v = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
            out[o] = alphabet[(v >> 18) & 0x3F]
            out[o + 1] = alphabet[(v >> 12) & 0x3F]
            out[o + 2] = alphabet[(v >> 6) & 0x3F]
            out[o + 3] = alphabet[v & 0x3F]
            i += 3
            o += 4
        rem = n - full
        if rem == 1:
            v = data[i] << 16
            out[o] = alphabet[(v >> 18) & 0x3F]
            out[o + 1] = alphabet[(v >> 12) & 0x3F]
            out[o + 2] = _PAD
            out[o + 3] = _PAD
        elif rem == 2:
            v = (data[i] << 16) | (data[i + 1] << 8)
            out[o] = alphabet[(v >> 18) & 0x3F]
            out[o + 1] = alphabet[(v >> 12) & 0x3F]
            out[o + 2] = alphabet[(v >> 6) & 0x3F]
            out[o + 3] = _PAD
        return bytes(out)
    finally:
        _release(creature, out_len, op)


def _b64_decode_raw(data, table, validate, creature, op):
    n = len(data)
    # ожидаемый выход: декод СЖИМАЕТ в 4/3 → out ≈ in * 3/4
    out_len = (n // 4) * 3 + 3
    creature = _charge(creature, n, out_len, op)
    try:
        # validate=False отбрасывает чужие символы — это проход по всему входу,
        # и он уже оплачен выше по длине входа, а не по остатку.
        acc = 0
        nbits = 0
        nchars = 0
        out = bytearray()
        pad_seen = 0
        for pos in range(n):
            ch = data[pos]
            if ch == _PAD:
                pad_seen += 1
                continue
            val = table[ch]
            if val < 0:
                if validate:
                    raise DecodeError(
                        "base64: character outside alphabet: {0!r}".format(
                            bytes([ch])), position=pos, kind="alphabet")
                continue
            if pad_seen and validate:
                raise DecodeError("base64: data after '=' padding",
                                  position=pos, kind="padding")
            acc = ((acc << 6) | val) & 0xFFFF   # держим окно малым
            nbits += 6
            nchars += 1
            if nbits >= 8:
                nbits -= 8
                out.append((acc >> nbits) & 0xFF)
        # значащих символов не может быть «4k+1»: одного символа не хватает даже
        # на один байт (6 бит < 8), это заведомо битая длина
        if nchars % 4 == 1:
            raise DecodeError(
                "base64: {0} significant characters is one more than a multiple of 4"
                .format(nchars), position=n, kind="length")
        return bytes(out)
    finally:
        _release(creature, out_len, op)


def b64encode(s, altchars=None, *, creature=None):
    """Закодировать в base64. altchars — двухсимвольная замена для '+/'."""
    s = _as_bytes(s)
    alphabet = _B64_STD
    if altchars is not None:
        altchars = _as_bytes(altchars, "altchars")
        if len(altchars) != 2:
            raise ValueError("altchars: exactly 2 characters expected")
        alphabet = _B64_STD[:62] + altchars
    return _b64_encode_raw(s, alphabet, creature, "b64encode")


def b64decode(s, altchars=None, validate=False, *, creature=None):
    """Раскодировать base64.

    validate=False (умолчание, как в stdlib) — символы вне алфавита МОЛЧА
    отбрасываются; битый блоб декодируется «успешно», выдавая мусор. Поведение
    сохранено ради совместимости, но помни о нём.
    validate=True — те же символы дают DecodeError с позицией.
    """
    s = _as_bytes(s)
    table = _R_B64_STD
    if altchars is not None:
        altchars = _as_bytes(altchars, "altchars")
        if len(altchars) != 2:
            raise ValueError("altchars: exactly 2 characters expected")
        table = _rev(_B64_STD[:62] + altchars)
    return _b64_decode_raw(s, table, validate, creature, "b64decode")


def standard_b64encode(s, *, creature=None):
    return b64encode(s, creature=creature)


def standard_b64decode(s, *, creature=None):
    return b64decode(s, creature=creature)


def urlsafe_b64encode(s, *, creature=None):
    """base64 с алфавитом '-_' вместо '+/' (RFC 4648, разд. 5)."""
    return _b64_encode_raw(_as_bytes(s), _B64_URL, creature, "urlsafe_b64encode")


def urlsafe_b64decode(s, *, creature=None):
    return _b64_decode_raw(_as_bytes(s), _R_B64_URL, False, creature,
                           "urlsafe_b64decode")


# ── base32 / base32hex (RFC 4648, разд. 6 и 7 — разные алфавиты) ────────────

def _b32_encode_raw(data, alphabet, creature, op):
    n = len(data)
    out_len = ((n + 4) // 5) * 8
    creature = _charge(creature, n, out_len, op)
    try:
        out = bytearray()
        for i in range(0, n, 5):
            chunk = data[i:i + 5]
            k = len(chunk)
            v = int.from_bytes(chunk + b"\x00" * (5 - k), "big")
            # сколько символов значащие: 1→2, 2→4, 3→5, 4→7, 5→8
            keep = (0, 2, 4, 5, 7, 8)[k]
            for j in range(8):
                if j < keep:
                    out.append(alphabet[(v >> (35 - 5 * j)) & 0x1F])
                else:
                    out.append(_PAD)
        return bytes(out)
    finally:
        _release(creature, out_len, op)


def _b32_decode_raw(data, table, casefold, map01, creature, op, upper_src):
    n = len(data)
    out_len = (n // 8) * 5 + 5
    creature = _charge(creature, n, out_len, op)
    try:
        if map01 is not None:
            map01 = _as_bytes(map01, "map01")
            if len(map01) != 1:
                raise ValueError("map01: exactly 1 character expected")
            data = data.replace(b"0", b"O").replace(b"1", map01)
        if casefold:
            data = data.upper()
        acc = 0
        nbits = 0
        out = bytearray()
        pad = 0
        for pos in range(len(data)):
            ch = data[pos]
            if ch == _PAD:
                pad += 1
                continue
            val = table[ch]
            if val < 0:
                raise DecodeError(
                    "base32: character outside alphabet: {0!r}".format(bytes([ch])),
                    position=pos, kind="alphabet")
            acc = ((acc << 5) | val) & 0xFFFF   # окно, а не длинное число
            nbits += 5
            if nbits >= 8:
                nbits -= 8
                out.append((acc >> nbits) & 0xFF)
        if (len(data)) % 8 != 0:
            raise DecodeError("base32: length is not a multiple of 8", position=len(data),
                              kind="length")
        return bytes(out)
    finally:
        _release(creature, out_len, op)


def b32encode(s, *, creature=None):
    return _b32_encode_raw(_as_bytes(s), _B32_STD, creature, "b32encode")


def b32decode(s, casefold=False, map01=None, *, creature=None):
    return _b32_decode_raw(_as_bytes(s), _R_B32_STD, casefold, map01,
                           creature, "b32decode", True)


def b32hexencode(s, *, creature=None):
    """base32 с расширенным hex-алфавитом (RFC 4648, разд. 7). Не то же, что b32."""
    return _b32_encode_raw(_as_bytes(s), _B32_HEX, creature, "b32hexencode")


def b32hexdecode(s, casefold=False, *, creature=None):
    return _b32_decode_raw(_as_bytes(s), _R_B32_HEX, casefold, None,
                           creature, "b32hexdecode", True)


# ── base16 (RFC 4648, разд. 8) ──────────────────────────────────────────────

def b16encode(s, *, creature=None):
    s = _as_bytes(s)
    n = len(s)
    out_len = n * 2
    creature = _charge(creature, n, out_len, "b16encode")
    try:
        out = bytearray(out_len)
        for i in range(n):
            b = s[i]
            out[2 * i] = _B16_STD[b >> 4]
            out[2 * i + 1] = _B16_STD[b & 0x0F]
        return bytes(out)
    finally:
        _release(creature, out_len, "b16encode")


def b16decode(s, casefold=False, *, creature=None):
    s = _as_bytes(s)
    n = len(s)
    out_len = n // 2
    creature = _charge(creature, n, out_len, "b16decode")
    try:
        if casefold:
            s = s.upper()
        if n % 2:
            raise DecodeError("base16: odd length", position=n,
                              kind="length")
        out = bytearray(out_len)
        for i in range(out_len):
            hi = _R_B16_STD[s[2 * i]]
            lo = _R_B16_STD[s[2 * i + 1]]
            if hi < 0:
                raise DecodeError(
                    "base16: character outside alphabet: {0!r}".format(
                        bytes([s[2 * i]])), position=2 * i, kind="alphabet")
            if lo < 0:
                raise DecodeError(
                    "base16: character outside alphabet: {0!r}".format(
                        bytes([s[2 * i + 1]])), position=2 * i + 1,
                    kind="alphabet")
            out[i] = (hi << 4) | lo
        return bytes(out)
    finally:
        _release(creature, out_len, "b16decode")


# ── base85 (RFC 1924) ────────────────────────────────────────────────────────

def b85encode(b, pad=False, *, creature=None):
    b = _as_bytes(b)
    n = len(b)
    if pad and n % 4:
        b = b + b"\x00" * (4 - n % 4)
        n = len(b)
    out_len = ((n + 3) // 4) * 5
    creature = _charge(creature, n, out_len, "b85encode")
    try:
        out = bytearray()
        for i in range(0, n, 4):
            chunk = b[i:i + 4]
            k = len(chunk)
            v = int.from_bytes(chunk + b"\x00" * (4 - k), "big")
            grp = bytearray(5)
            for j in range(4, -1, -1):
                grp[j] = _B85_STD[v % 85]
                v //= 85
            out += grp[:k + 1] if k < 4 else grp
        return bytes(out)
    finally:
        _release(creature, out_len, "b85encode")


def b85decode(b, *, creature=None):
    b = _as_bytes(b)
    n = len(b)
    out_len = (n // 5) * 4 + 4
    creature = _charge(creature, n, out_len, "b85decode")
    try:
        out = bytearray()
        i = 0
        while i < n:
            chunk = b[i:i + 5]
            k = len(chunk)
            if k == 1:
                raise DecodeError("base85: trailing group of length 1",
                                  position=i, kind="length")
            v = 0
            for j in range(5):
                if j < k:
                    ch = chunk[j]
                    val = _R_B85_STD[ch]
                    if val < 0:
                        raise DecodeError(
                            "base85: character outside alphabet: {0!r}".format(
                                bytes([ch])), position=i + j, kind="alphabet")
                else:
                    val = 84            # добивка максимальным символом
                v = v * 85 + val
            if v > 0xFFFFFFFF:
                raise DecodeError("base85: group exceeds 32 bits",
                                  position=i, kind="range")
            grp = v.to_bytes(4, "big")
            out += grp if k == 5 else grp[:k - 1]
            i += 5
        return bytes(out)
    finally:
        _release(creature, out_len, "b85decode")


# ── Ascii85 (Adobe) ──────────────────────────────────────────────────────────

def a85encode(b, *, foldspaces=False, wrapcol=0, pad=False, adobe=False,
              creature=None):
    """Ascii85. foldspaces — 'y' вместо четырёх пробелов; adobe — обрамление
    <~ ~>; wrapcol — перенос строк каждые N символов."""
    b = _as_bytes(b)
    n = len(b)
    if pad and n % 4:
        b = b + b"\x00" * (4 - n % 4)
        n = len(b)
    body_len = ((n + 3) // 4) * 5
    out_len = body_len + (4 if adobe else 0)
    if wrapcol:
        # wrapcol=1 даёт по переводу строки на каждый символ — выход растёт
        # вдвое сверх обычного роста. Параметр под контролем скрипта, поэтому
        # учитываем его в заряде, а абсурдные значения стоят дорого.
        wrap = max(int(wrapcol), 1)
        out_len += out_len // wrap + 1
    creature = _charge(creature, n, out_len, "a85encode")
    try:
        out = bytearray()
        for i in range(0, n, 4):
            chunk = b[i:i + 4]
            k = len(chunk)
            v = int.from_bytes(chunk + b"\x00" * (4 - k), "big")
            if k == 4 and v == 0:
                out.append(ord("z"))
                continue
            if k == 4 and foldspaces and v == 0x20202020:
                out.append(ord("y"))
                continue
            grp = bytearray(5)
            for j in range(4, -1, -1):
                grp[j] = _A85_START + (v % 85)
                v //= 85
            out += grp[:k + 1] if k < 4 else grp
        if wrapcol:
            wrap = max(int(wrapcol), 1)
            if adobe:
                wrap = max(wrap, 2)
            wrapped = bytearray()
            if adobe:
                wrapped += b"<~"
            col = len(wrapped)
            for ch in out:
                if col >= wrap:
                    wrapped.append(0x0A)
                    col = 0
                wrapped.append(ch)
                col += 1
            if adobe:
                if col + 2 > wrap:
                    wrapped.append(0x0A)
                wrapped += b"~>"
            return bytes(wrapped)
        if adobe:
            return b"<~" + bytes(out) + b"~>"
        return bytes(out)
    finally:
        _release(creature, out_len, "a85encode")


def a85decode(b, *, foldspaces=False, adobe=False, ignorechars=b" \t\n\r\v",
              creature=None):
    b = _as_bytes(b)
    n = len(b)
    out_len = (n // 5) * 4 + 4
    creature = _charge(creature, n, out_len, "a85decode")
    try:
        ignore = set(_as_bytes(ignorechars, "ignorechars"))
        data = b
        if adobe:
            body = data.strip(bytes(sorted(ignore)) or b"")
            if not body.startswith(b"<~"):
                raise DecodeError("Ascii85: Adobe framing must start with '<~'",
                                  position=0, kind="framing")
            if not body.endswith(b"~>"):
                raise DecodeError("Ascii85: Adobe framing must end with '~>'",
                                  position=len(body), kind="framing")
            data = body[2:-2]
        out = bytearray()
        grp = []
        for pos in range(len(data)):
            ch = data[pos]
            if ch in ignore:
                continue
            if ch == ord("z") and not grp:
                out += b"\x00\x00\x00\x00"
                continue
            if ch == ord("y") and foldspaces and not grp:
                out += b"    "
                continue
            if ch < _A85_START or ch > _A85_START + 84:
                raise DecodeError(
                    "Ascii85: character outside alphabet: {0!r}".format(bytes([ch])),
                    position=pos, kind="alphabet")
            grp.append(ch - _A85_START)
            if len(grp) == 5:
                v = 0
                for d in grp:
                    v = v * 85 + d
                if v > 0xFFFFFFFF:
                    raise DecodeError("Ascii85: group exceeds 32 bits",
                                      position=pos, kind="range")
                out += v.to_bytes(4, "big")
                grp = []
        if grp:
            k = len(grp)
            if k == 1:
                raise DecodeError("Ascii85: trailing group of length 1",
                                  position=len(data), kind="length")
            v = 0
            for d in grp + [84] * (5 - k):
                v = v * 85 + d
            if v > 0xFFFFFFFF:
                raise DecodeError("Ascii85: final group exceeds 32 bits",
                                  position=len(data), kind="range")
            out += v.to_bytes(4, "big")[:k - 1]
        return bytes(out)
    finally:
        _release(creature, out_len, "a85decode")


# ── устаревшие, но встречающиеся ─────────────────────────────────────────────

_MAXLINESIZE = 76
_MAXBINSIZE = (_MAXLINESIZE // 4) * 3


def encodebytes(s, *, creature=None):
    """base64 с переводом строки каждые 76 символов (устаревшее API stdlib)."""
    s = _as_bytes(s)
    n = len(s)
    out_len = ((n + 2) // 3) * 4 + (n // _MAXBINSIZE + 1) * 2
    creature = _charge(creature, n, out_len, "encodebytes")
    try:
        pieces = []
        for i in range(0, n, _MAXBINSIZE):
            chunk = s[i:i + _MAXBINSIZE]
            pieces.append(_b64_encode_raw(chunk, _B64_STD, None, "encodebytes"))
            pieces.append(b"\n")
        return b"".join(pieces)
    finally:
        _release(creature, out_len, "encodebytes")


def decodebytes(s, *, creature=None):
    """Раскодировать base64, игнорируя переводы строк."""
    return _b64_decode_raw(_as_bytes(s), _R_B64_STD, False, creature,
                           "decodebytes")


# ── смежное из binascii ──────────────────────────────────────────────────────

def hexlify(data, sep=None, bytes_per_sep=1, *, creature=None):
    """Шестнадцатеричный дамп строчными буквами. sep — разделитель групп."""
    data = _as_bytes(data)
    n = len(data)
    out_len = n * 2 + (n if sep else 0)
    creature = _charge(creature, n, out_len, "hexlify")
    try:
        hexed = data.hex() if sep is None else data.hex(
            _as_bytes(sep, "sep").decode("ascii"), bytes_per_sep)
        return hexed.encode("ascii")
    finally:
        _release(creature, out_len, "hexlify")


def unhexlify(hexstr, *, creature=None):
    """Обратно из шестнадцатеричного (регистр любой, длина обязана быть чётной)."""
    hexstr = _as_bytes(hexstr)
    n = len(hexstr)
    out_len = n // 2
    creature = _charge(creature, n, out_len, "unhexlify")
    try:
        if n % 2:
            raise DecodeError("hex: odd length", position=n, kind="length")
        out = bytearray(out_len)
        for i in range(out_len):
            hi = _hexval(hexstr[2 * i], 2 * i)
            lo = _hexval(hexstr[2 * i + 1], 2 * i + 1)
            out[i] = (hi << 4) | lo
        return bytes(out)
    finally:
        _release(creature, out_len, "unhexlify")


def _hexval(ch, pos):
    if 0x30 <= ch <= 0x39:
        return ch - 0x30
    if 0x41 <= ch <= 0x46:
        return ch - 0x41 + 10
    if 0x61 <= ch <= 0x66:
        return ch - 0x61 + 10
    raise DecodeError("hex: not a hexadecimal digit: {0!r}".format(
        bytes([ch])), position=pos, kind="alphabet")


def a2b_base64(data, strict_mode=False, *, creature=None):
    """binascii-совместимый декод base64. strict_mode ≈ validate=True."""
    return _b64_decode_raw(_as_bytes(data), _R_B64_STD, strict_mode, creature,
                           "a2b_base64")


def b2a_base64(data, newline=True, *, creature=None):
    """binascii-совместимый кодек base64; newline=True добавляет '\\n'."""
    out = _b64_encode_raw(_as_bytes(data), _B64_STD, creature, "b2a_base64")
    return out + b"\n" if newline else out
