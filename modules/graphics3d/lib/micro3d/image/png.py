# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.png — PNG: распознавание, декодер, минимальный кодер (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.5).

Алгоритмы — порт из microimg (2D-либа Дмитрия, `imgcodec/_png.py`; его код, перенос разрешён), под
вегетативку micro3d и модель `image.model.Image` (порядок каналов RGB(A), хранение как в файле).
Политика — строгая: битая CRC, обрыв, лишние/недостающие данные распаковки — исключение, а не
«починенная» картинка (текстура из мусора хуже громкой ошибки).

Защита (канон вегетативки): заголовку не верим — ожидаемый размер распакованных строк считается из
IHDR, распаковка идёт потоком с жёстким потолком (zlib-бомба гаснет на первом лишнем куске), память
заряжается ДО выделения, работа — построчно батчем.
"""
import array as _array
import struct as _struct
import zlib as _zlib

from ..core.constants import LITTLE_ENDIAN
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from .model import Image

PNG_SIG = b"\x89PNG\r\n\x1a\n"

#: каналов в строке PNG по типу цвета; допустимые глубины
_CT_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_CT_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}

#: проходы Adam7: (x0, y0, шаг x, шаг y)
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
          (0, 1, 1, 2))
_LITTLE = LITTLE_ENDIAN


def sniff_png(data):
    return len(data) >= 8 and bytes(data[:8]) == PNG_SIG


def png_chunk(tag, payload):
    """Чанк PNG: длина, тип, данные, CRC."""
    return (_struct.pack(">I", len(payload)) + tag + payload +
            _struct.pack(">I", _zlib.crc32(tag + payload) & 0xFFFFFFFF))


def encode_png(width, height, channels, data, h, level=6):
    """8-битная картинка (bytes/bytearray/array 'B', строки сверху вниз, каналы RGB(A) или серый) →
    байты PNG (фильтр None, zlib)."""
    if channels not in (1, 2, 3, 4):
        raise MalformedError("encode_png: каналов 1–4")
    if len(data) != width * height * channels:
        raise MalformedError("rgba8: размер не совпадает с width*height*%d" % channels)
    stride = width * channels
    h.stress()
    h.stress_amount(height * stride / 4096.0)
    with h.scope():
        h.charge(2 * height * (stride + 1))          # строки с байтом фильтра + копия для zlib
        raw = bytearray()
        mv = memoryview(bytes(data))
        for y in range(height):
            raw.append(0)
            raw += mv[y * stride:(y + 1) * stride]
        idat = _zlib.compress(bytes(raw), level)
    ct = {1: 0, 2: 4, 3: 2, 4: 6}[channels]
    return (PNG_SIG + png_chunk(b"IHDR", _struct.pack(">IIBBBBB", width, height, 8, ct, 0, 0, 0)) +
            png_chunk(b"IDAT", idat) + png_chunk(b"IEND", b""))


# ─────────────────────────────────────────────────────────────────────────────
# разбор
# ─────────────────────────────────────────────────────────────────────────────

def _chunks(data, h):
    """(тип, начало данных, длина) каждого чанка до IEND; границы и CRC проверены."""
    n = len(data)
    pos = 8
    while True:
        h.stress()
        if pos + 8 > n:
            raise MalformedError("PNG оборван: нет IEND")
        (length,) = _struct.unpack_from(">I", data, pos)
        ctype = bytes(data[pos + 4:pos + 8])
        start = pos + 8
        end = start + length
        if end + 4 > n:
            raise MalformedError("PNG: чанк %r длиной %d выходит за файл" % (ctype, length))
        (crc,) = _struct.unpack_from(">I", data, end)
        if _zlib.crc32(data[pos + 4:end]) & 0xFFFFFFFF != crc:
            raise MalformedError("PNG: плохая CRC чанка %r" % (ctype,))
        yield ctype, start, length
        if ctype == b"IEND":
            return
        pos = end + 4


def _stride(width, channels, depth):
    return (width * channels * depth + 7) // 8


def _pass_dims(width, height, interlace):
    """[(x0, y0, шаг x, шаг y, ширина прохода, высота прохода)] — один проход без чересстрочности."""
    if not interlace:
        return [(0, 0, 1, 1, width, height)]
    out = []
    for xs, ys, dx, dy in _ADAM7:
        pw = 0 if width <= xs else (width - xs + dx - 1) // dx
        ph = 0 if height <= ys else (height - ys + dy - 1) // dy
        out.append((xs, ys, dx, dy, pw, ph))
    return out


def _inflate(idat, cap, h):
    """Распаковка потоком с потолком `cap` байт: бомба гаснет на первом лишнем куске. Память `cap`
    заряжает вызывающий ДО распаковки."""
    d = _zlib.decompressobj()
    out = bytearray()
    feed = bytes(idat)
    try:
        while True:
            h.stress()
            chunk = d.decompress(feed, 1 << 16)
            feed = d.unconsumed_tail
            if chunk:
                if len(out) + len(chunk) > cap:
                    raise DecodeError("PNG: распакованных данных больше, чем объявлено (бомба/порча)")
                out += chunk
            if d.eof or (not feed and not chunk):
                break
        rest = d.flush()
        if rest:
            if len(out) + len(rest) > cap:
                raise DecodeError("PNG: распакованных данных больше, чем объявлено (бомба/порча)")
            out += rest
    except _zlib.error as e:
        raise MalformedError("PNG: ошибка zlib (%s)" % e)
    return out


def _paeth(a, b, c):
    p = a + b - c
    pa = p - a if p >= a else a - p
    pb = p - b if p >= b else b - p
    pc = p - c if p >= c else c - p
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_rows(raw, pos, rows, stride, bpp, h):
    """Снять фильтры строк одного прохода → (список строк bytearray, новая позиция)."""
    prev = bytearray(stride)
    out = []
    rlen = len(raw)
    for _ in range(rows):
        h.stress()
        h.stress_amount(stride / 64.0)
        if pos + 1 + stride > rlen:
            raise MalformedError("PNG: строка оборвана")
        ft = raw[pos]
        cur = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ft == 1:                                   # Sub
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ft == 2:                                 # Up
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ft == 3:                                 # Average
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:                                 # Paeth
            for i in range(stride):
                if i >= bpp:
                    cur[i] = (cur[i] + _paeth(cur[i - bpp], prev[i], prev[i - bpp])) & 0xFF
                else:
                    cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ft != 0:
            raise MalformedError("PNG: неизвестный фильтр строки %d" % ft)
        out.append(cur)
        prev = cur
    return out, pos


def _samples(row, n, depth):
    """Значения отсчётов строки (n штук): bytes для 8 бит, array 'H' для 16, список для 1/2/4."""
    if depth == 8:
        return row[:n]
    if depth == 16:
        a = _array.array("H")
        a.frombytes(bytes(row[:2 * n]))
        if _LITTLE:
            a.byteswap()
        return a
    mask = (1 << depth) - 1
    per = 8 // depth
    out = []
    for i in range(n):
        out.append((row[i // per] >> (8 - depth * (i % per + 1))) & mask)
    return out


_SCALE_SUB8 = {1: 255, 2: 85, 4: 17, 8: 1}


def _emit(samples, pw, ct, depth, och, palette, trns, maxv):
    """Отсчёты строки прохода → значения выходных каналов (список/массив длиной pw·och)."""
    if ct == 0:
        k = _SCALE_SUB8[depth] if depth < 8 else 1
        if och == 1:
            return samples if k == 1 else [v * k for v in samples]
        out = []
        for v in samples[:pw]:
            out.append(v * k)
            out.append(0 if v == trns else maxv)
        return out
    if ct == 2:
        if och == 3:
            return samples
        out = []
        for x in range(pw):
            r = samples[3 * x]; g = samples[3 * x + 1]; b = samples[3 * x + 2]
            out.extend((r, g, b, 0 if (r, g, b) == trns else maxv))
        return out
    if ct == 3:
        out = []
        plen = len(palette)
        for i in samples[:pw]:
            if i >= plen:
                raise MalformedError("PNG: индекс палитры %d вне палитры (%d)" % (i, plen))
            out.extend(palette[i])
        return out
    return samples                                   # 4 (серый+альфа), 6 (RGBA) — как есть


def decode_png(data, h):
    """Байты PNG → `Image`. Все типы цвета и глубины, палитра + tRNS, Adam7."""
    if not sniff_png(data):
        raise MalformedError("не PNG (сигнатура)")
    h.stress()
    h.stress_amount(len(data) / 4096.0)
    ihdr = None
    palette = None
    trns = None
    idat = []
    for ctype, start, length in _chunks(data, h):
        if ihdr is None and ctype != b"IHDR":
            raise MalformedError("PNG: IHDR не первый")
        if ctype == b"IHDR":
            if length != 13:
                raise MalformedError("PNG: длина IHDR ≠ 13")
            ihdr = _struct.unpack_from(">IIBBBBB", data, start)
        elif ctype == b"PLTE":
            if length % 3 or length == 0:
                raise MalformedError("PNG: длина PLTE не кратна 3")
            palette = [tuple(data[start + i:start + i + 3]) for i in range(0, length, 3)]
        elif ctype == b"tRNS":
            trns = bytes(data[start:start + length])
        elif ctype == b"IDAT":
            idat.append(bytes(data[start:start + length]))
    if ihdr is None:
        raise MalformedError("PNG: нет IHDR")
    if not idat:
        raise MalformedError("PNG: нет IDAT")
    width, height, depth, ct, comp, filt, interlace = ihdr
    if ct not in _CT_CHANNELS or depth not in _CT_DEPTHS[ct]:
        raise MalformedError("PNG: тип цвета %d с глубиной %d недопустим" % (ct, depth))
    if comp != 0 or filt != 0 or interlace not in (0, 1):
        raise UnsupportedError("PNG: неизвестный метод сжатия/фильтра/чересстрочности")
    if width == 0 or height == 0:
        raise MalformedError("PNG: нулевой размер")
    # заголовку не верим: разрядность сторон и площади — до любой арифметики над ними (§14)
    h.bits_cost(width, 24)
    h.bits_cost(height, 24)
    h.bits_cost(width * height, 30)
    if ct == 3 and palette is None:
        raise MalformedError("PNG: палитровая картинка без PLTE")
    ich = _CT_CHANNELS[ct]
    # tRNS → ключ прозрачности (серый, RGB) или альфа палитры
    key = None
    if trns is not None:
        if ct == 0:
            if len(trns) < 2:
                raise MalformedError("PNG: tRNS короток")
            key = (trns[0] << 8) | trns[1]
        elif ct == 2:
            if len(trns) < 6:
                raise MalformedError("PNG: tRNS короток")
            key = tuple((trns[2 * i] << 8) | trns[2 * i + 1] for i in range(3))
        elif ct == 3:
            pal_a = list(trns) + [255] * (len(palette) - len(trns))
            palette = [p + (pal_a[i],) for i, p in enumerate(palette)]
    if ct == 3:
        och = len(palette[0])
    else:
        och = {0: 2 if key is not None else 1, 2: 4 if key is not None else 3, 4: 2, 6: 4}[ct]
    code = "H" if depth == 16 else "B"
    maxv = 65535 if depth == 16 else 255
    passes = _pass_dims(width, height, interlace)
    expected = sum(ph * (1 + _stride(pw, ich, depth)) for (_x, _y, _dx, _dy, pw, ph) in passes
                   if pw and ph)
    h.charge(expected)                                # распакованные строки — до распаковки
    raw = _inflate(b"".join(idat), expected, h)
    if len(raw) < expected:
        raise MalformedError("PNG: распакованных данных меньше, чем объявлено (оборван)")
    out = h.alloc_array(code, width * height * och, 0)
    bpp = max(1, ich * depth // 8)
    pos = 0
    for xs, ys, dx, dy, pw, ph in passes:
        if not pw or not ph:
            continue
        stride = _stride(pw, ich, depth)
        rows, pos = _unfilter_rows(raw, pos, ph, stride, bpp, h)
        for r, row in enumerate(rows):
            vals = _emit(_samples(row, pw * ich, depth), pw, ct, depth, och, palette, key, maxv)
            y = ys + r * dy
            base = (y * width + xs) * och
            if dx == 1:
                out[base:base + pw * och] = _array.array(code, vals)
            else:
                end = (y * width + width) * och
                for c in range(och):
                    out[base + c:end:dx * och] = _array.array(code, vals[c::och])
    return Image(width, height, och, out, "srgb")
