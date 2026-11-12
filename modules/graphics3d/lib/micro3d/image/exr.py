# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.exr — OpenEXR, однослойный scanline (АРХ_IO §6): запись float-кадров и элементов рендера
каналами по именам (half/float, сжатие NONE/ZIPS/ZIP) и чтение NONE/ZIPS/ZIP/RLE (PIZ, PXR24, B44,
DWA, тайлы, многослойные — честный отказ). По открытому описанию формата: магия, версия 2,
атрибуты заголовка (`channels`, `compression`, `dataWindow`, `displayWindow`, `lineOrder`,
`pixelAspectRatio`, `screenWindowCenter`, `screenWindowWidth`), таблица смещений, куски строк
(каналы по алфавиту, внутри — пиксели строки). ZIP/ZIPS: байты разведены на чётные/нечётные
половины и разностный предиктор, затем zlib."""
import array as _array
import struct
import zlib

from ..core.errors import MalformedError, UnsupportedError
from .model import Image

MAGIC = 20000630
_HALF, _FLOAT, _UINT = 1, 2, 0
_COMP = {"none": 0, "rle": 1, "zips": 2, "zip": 3}
_LINES = {0: 1, 1: 1, 2: 1, 3: 16}
_P_SIDE = 1 << 16
_P_AREA = 1 << 28
_P_CHANNELS = 1024


def sniff_exr(data):
    return len(data) >= 4 and struct.unpack_from("<I", data, 0)[0] == MAGIC


# ── ZIP-предиктор (обратимо) ──
def _predict(raw):
    n = len(raw)
    t = bytearray(n)
    half = (n + 1) // 2
    t[:half] = raw[0::2]
    t[half:] = raw[1::2]
    if n:
        prev = t[0]
        for i in range(1, n):
            cur = t[i]
            t[i] = (cur - prev + 384) & 0xFF
            prev = cur
    return bytes(t)


def _unpredict(t):
    t = bytearray(t)
    n = len(t)
    for i in range(1, n):
        t[i] = (t[i - 1] + t[i] - 128) & 0xFF
    half = (n + 1) // 2
    raw = bytearray(n)
    raw[0::2] = t[:half]
    raw[1::2] = t[half:]
    return bytes(raw)


def _rle_decode(src, want):
    out = bytearray()
    i = 0
    n = len(src)
    while i < n:
        c = src[i] if src[i] < 128 else src[i] - 256
        i += 1
        if c < 0:
            k = -c
            if i + k > n:
                raise MalformedError("EXR RLE: run past the end")
            out += src[i:i + k]
            i += k
        else:
            if i >= n:
                raise MalformedError("EXR RLE: repeat without a byte")
            out += bytes((src[i],)) * (c + 1)
            i += 1
        if len(out) > want:
            raise MalformedError("EXR RLE: unpacked more than the line")
    return bytes(out)


# ── запись ──
def _attr(name, typ, value):
    return name.encode() + b"\0" + typ.encode() + b"\0" + struct.pack("<i", len(value)) + value


def encode_exr(width, height, channels, h, pixel_type="half", compression="zip"):
    """Каналы {имя: array/список float длиной width·height (строки сверху вниз)} → байты .exr."""
    if pixel_type not in ("half", "float"):
        raise MalformedError("encode_exr: pixel_type — half|float")
    if compression not in ("none", "zips", "zip"):
        raise MalformedError("encode_exr: compression — none|zips|zip")
    if not channels:
        raise MalformedError("encode_exr: no channels")
    names = sorted(channels)
    for nm in names:
        if not nm or "\0" in nm or len(nm.encode()) > 255:
            raise MalformedError("encode_exr: channel name %r" % (nm,))
        if len(channels[nm]) != width * height:
            raise MalformedError("encode_exr: channel %r — %d values ≠ %d×%d" % (nm, len(channels[nm]), width, height))
    h.stress()
    h.stress_amount(width * height * len(names) / 1024.0)
    h.charge(width * height * len(names) * 8)
    pt = _HALF if pixel_type == "half" else _FLOAT
    code = "e" if pt == _HALF else "f"
    chl = b"".join(nm.encode() + b"\0" + struct.pack("<iB3xii", pt, 0, 1, 1) for nm in names) + b"\0"
    box = struct.pack("<iiii", 0, 0, width - 1, height - 1)
    comp = _COMP[compression]
    head = (struct.pack("<II", MAGIC, 2) + _attr("channels", "chlist", chl)
            + _attr("compression", "compression", bytes((comp,)))
            + _attr("dataWindow", "box2i", box) + _attr("displayWindow", "box2i", box)
            + _attr("lineOrder", "lineOrder", b"\0") + _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0))
            + _attr("screenWindowCenter", "v2f", struct.pack("<ff", 0.0, 0.0))
            + _attr("screenWindowWidth", "float", struct.pack("<f", 1.0)) + b"\0")
    lines = _LINES[comp]
    nblocks = (height + lines - 1) // lines
    chunks = []
    for b in range(nblocks):
        h.stress()
        y0 = b * lines
        raw = bytearray()
        for y in range(y0, min(height, y0 + lines)):
            for nm in names:
                src = channels[nm]
                vals = [max(-65504.0, min(65504.0, float(v))) if pt == _HALF else float(v)
                        for v in src[y * width:(y + 1) * width]]
                raw += struct.pack("<%d%s" % (width, code), *vals)
        if comp:
            z = zlib.compress(_predict(bytes(raw)))
            data = z if len(z) < len(raw) else bytes(raw)
        else:
            data = bytes(raw)
        chunks.append(struct.pack("<ii", y0, len(data)) + data)
    off = len(head) + 8 * nblocks
    table = bytearray()
    for c in chunks:
        table += struct.pack("<Q", off)
        off += len(c)
    return head + bytes(table) + b"".join(chunks)


# ── чтение ──
def _cstr(data, p, n, what):
    q = data.find(b"\0", p, min(n, p + 256))
    if q < 0:
        raise MalformedError("EXR: %s without a terminating zero" % what)
    return data[p:q].decode("latin-1"), q + 1


def decode_exr_channels(data, h):
    """Байты .exr → (ширина, высота, {имя: array 'f'}) — каналы как есть (half → float)."""
    data = bytes(data)
    n = len(data)
    if not sniff_exr(data) or n < 8:
        raise MalformedError("not EXR (magic)")
    h.stress()
    h.stress_amount(n / 4096.0)
    ver = struct.unpack_from("<I", data, 4)[0]
    if ver & 0xFF != 2:
        raise UnsupportedError("EXR: version %d" % (ver & 0xFF))
    if ver & 0x1E00:
        raise UnsupportedError("EXR: tiled/deep/multipart are not supported")
    p = 8
    attrs = {}
    while True:
        if p >= n:
            raise MalformedError("EXR: header without an end")
        if data[p] == 0:
            p += 1
            break
        name, p = _cstr(data, p, n, "attribute name")
        typ, p = _cstr(data, p, n, "attribute type")
        if p + 4 > n:
            raise MalformedError("EXR: attribute size past the end")
        sz = struct.unpack_from("<i", data, p)[0]
        p += 4
        if sz < 0 or p + sz > n:
            raise MalformedError("EXR: attribute %r past the end" % name)
        attrs[name] = (typ, data[p:p + sz])
        p += sz
        h.stress()
        if len(attrs) > 4096:
            raise MalformedError("EXR: more than 4096 attributes")
    for need in ("channels", "compression", "dataWindow"):
        if need not in attrs:
            raise MalformedError("EXR: no attribute %s" % need)
    comp = attrs["compression"][1][:1]
    if len(comp) != 1:
        raise MalformedError("EXR: compression is empty")
    comp = comp[0]
    if comp not in _LINES:
        raise UnsupportedError("EXR: compression %d (NONE/RLE/ZIPS/ZIP are read)" % comp)
    dw = attrs["dataWindow"][1]
    if len(dw) != 16:
        raise MalformedError("EXR: dataWindow")
    x0, y0, x1, y1 = struct.unpack("<iiii", dw)
    w, ht = x1 - x0 + 1, y1 - y0 + 1
    if w <= 0 or ht <= 0:
        raise MalformedError("EXR: empty data window")
    h.strangeness(w, _P_SIDE)
    h.strangeness(ht, _P_SIDE)
    h.strangeness(w * ht, _P_AREA)
    chl = attrs["channels"][1]
    chans = []
    q = 0
    while q < len(chl) and chl[q] != 0:
        nm, q = _cstr(chl, q, len(chl), "channel name")
        if q + 16 > len(chl):
            raise MalformedError("EXR: channel past the list")
        pt, _pl, xs, ys = struct.unpack_from("<iB3xii", chl, q)
        q += 16
        if pt not in (_HALF, _FLOAT, _UINT):
            raise MalformedError("EXR: pixel type %d" % pt)
        if xs != 1 or ys != 1:
            raise UnsupportedError("EXR: channel subsampling is not supported")
        chans.append((nm, pt))
        h.strangeness(len(chans), _P_CHANNELS)
    if not chans:
        raise MalformedError("EXR: no channels")
    chans.sort()
    h.stress_amount(w * ht * len(chans) / 1024.0)
    h.charge(w * ht * len(chans) * 4 * 2)
    out = {nm: _array.array("f", bytes(4 * w * ht)) for nm, _pt in chans}
    lines = _LINES[comp]
    nblocks = (ht + lines - 1) // lines
    if p + 8 * nblocks > n:
        raise MalformedError("EXR: offset table past the end")
    offs = struct.unpack_from("<%dQ" % nblocks, data, p)
    sizes = {_HALF: 2, _FLOAT: 4, _UINT: 4}
    codes = {_HALF: "e", _FLOAT: "f", _UINT: "I"}
    row_bytes = sum(sizes[pt] for _n, pt in chans) * w
    for b, off in enumerate(offs):
        h.stress()
        if off + 8 > n:
            raise MalformedError("EXR: chunk %d past the end" % b)
        yy, ln = struct.unpack_from("<ii", data, off)
        if ln < 0 or off + 8 + ln > n:
            raise MalformedError("EXR: chunk %d — length past the end" % b)
        ys = yy - y0
        if ys < 0 or ys >= ht:
            raise MalformedError("EXR: line chunk %d outside the window" % yy)
        nl = min(lines, ht - ys)
        want = row_bytes * nl
        raw = data[off + 8:off + 8 + ln]
        if comp and ln < want:
            if comp == 1:
                raw = _unpredict(_rle_decode(raw, want))
            else:
                d = zlib.decompressobj()
                try:
                    raw = d.decompress(raw, want + 1)
                except zlib.error as e:
                    raise MalformedError("EXR: broken zlib (%s)" % e) from None
                raw = _unpredict(raw)
        if len(raw) != want:
            raise MalformedError("EXR: chunk %d — %d bytes ≠ %d" % (b, len(raw), want))
        r = 0
        for k in range(nl):
            y = ys + k
            for nm, pt in chans:
                cnt = w
                vals = struct.unpack_from("<%d%s" % (cnt, codes[pt]), raw, r)
                r += cnt * sizes[pt]
                dst = out[nm]
                dst[y * w:(y + 1) * w] = _array.array("f", vals)
    return w, ht, out


def decode_exr(data, h):
    """Байты .exr → `Image` (float, линейный): RGB(A) по каналам R, G, B (A), иначе — первый канал
    серым. Все каналы по именам — `decode_exr_channels`."""
    w, ht, ch = decode_exr_channels(data, h)
    names = [c for c in ("R", "G", "B", "A") if c in ch]
    if names[:3] != ["R", "G", "B"]:
        names = [sorted(ch)[0]]
    nc = len(names)
    px = _array.array("f", bytes(4 * w * ht * nc))
    for k, nm in enumerate(names):
        src = ch[nm]
        px[k::nc] = src
    return Image(w, ht, nc, px, "linear")
