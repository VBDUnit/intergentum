# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Golden-набор форматов стенда изображений (навык content-modules §10): по маленькому полному файлу на каждый формат,
который модуль читает. Пишет библиотека только png, apng, gif и jpeg — остальные файлы собираются здесь по их
спецификациям руками: картинка 4×3 одного цвета (векторные — фигура того же размера).

Сборщики — данные теста, не код системы: `struct` и `zlib` нужны только чтобы составить байты файла.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import struct

WIDTH = 4
HEIGHT = 3
#: Цвет картинки: (r, g, b).
RGB = (200, 40, 20)


def _rows_bgr(width, height, pad_to=1):
    r, g, b = RGB
    row = bytes((b, g, r)) * width
    row += b'\x00' * ((-len(row)) % pad_to)
    return row * height


def bmp(width=WIDTH, height=HEIGHT):
    pixels = _rows_bgr(width, height, 4)
    info = struct.pack('<IiiHHIIiiII', 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    offset = 14 + len(info)
    return b'BM' + struct.pack('<IHHI', offset + len(pixels), 0, 0, offset) + info + pixels


def dib(width=WIDTH, height=HEIGHT):
    pixels = _rows_bgr(width, height, 4)
    return struct.pack('<IiiHHIIiiII', 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0) + pixels


def tga(width=WIDTH, height=HEIGHT):
    header = struct.pack('<BBBHHBHHHHBB', 0, 0, 2, 0, 0, 0, 0, 0, width, height, 24, 0)
    return header + _rows_bgr(width, height)


def qoi(width=WIDTH, height=HEIGHT):
    r, g, b = RGB
    body = bytearray(b'qoif' + struct.pack('>II', width, height) + bytes((3, 0)))
    body += bytes((0xFE, r, g, b))
    rest = width * height - 1
    while rest:
        run = min(rest, 62)
        body.append(0xC0 | (run - 1))
        rest -= run
    return bytes(body) + b'\x00' * 7 + b'\x01'


def pnm(width=WIDTH, height=HEIGHT):
    return b'P6\n%d %d\n255\n' % (width, height) + bytes(RGB) * (width * height)


def pcx(width=WIDTH, height=HEIGHT):
    per_line = width + (width % 2)
    header = bytearray(128)
    header[0], header[1], header[2], header[3] = 0x0A, 5, 1, 8
    struct.pack_into('<HHHHHH', header, 4, 0, 0, width - 1, height - 1, 72, 72)
    header[65] = 3
    struct.pack_into('<HH', header, 66, per_line, 1)
    body = bytearray()
    for _ in range(height):
        for value in RGB:                                  # значения < 0xC0 пишутся без повтора
            line = bytes((value,)) * width + b'\x00' * (per_line - width)
            for byte in line:
                if byte >= 0xC0:
                    body.append(0xC1)
                body.append(byte)
    return bytes(header) + bytes(body)


def ico(width=WIDTH, height=HEIGHT):
    xor = _rows_bgr(width, height, 4)
    mask = (b'\x00' * ((width + 31) // 32 * 4)) * height
    image = struct.pack('<IiiHHIIiiII', 40, width, height * 2, 1, 24, 0, len(xor) + len(mask), 0, 0, 0, 0) + xor + mask
    entry = struct.pack('<BBBBHHII', width, height, 0, 0, 1, 24, len(image), 22)
    return struct.pack('<HHH', 0, 1, 1) + entry + image


def tiff(width=WIDTH, height=HEIGHT):
    pixels = bytes(RGB) * (width * height)
    count = 11
    ifd_size = 2 + count * 12 + 4
    bits_at = 8 + ifd_size
    pixels_at = bits_at + 6
    entries = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 3, bits_at), (259, 3, 1, 1), (262, 3, 1, 2),
               (273, 4, 1, pixels_at), (277, 3, 1, 3), (278, 4, 1, height), (279, 4, 1, len(pixels)),
               (284, 3, 1, 1), (296, 3, 1, 1)]
    out = bytearray(b'II*\x00' + struct.pack('<I', 8) + struct.pack('<H', count))
    for tag, kind, number, value in entries:
        if kind == 3 and number == 1:
            out += struct.pack('<HHIHH', tag, kind, number, value, 0)
        else:
            out += struct.pack('<HHII', tag, kind, number, value)
    out += b'\x00\x00\x00\x00' + struct.pack('<HHH', 8, 8, 8) + pixels
    return bytes(out)


def xbm(width=WIDTH, height=HEIGHT):
    row = (width + 7) // 8
    bits = ', '.join('0x0f' for _ in range(row * height))
    return (b'#define g_width %d\n#define g_height %d\nstatic unsigned char g_bits[] = {\n  %s };\n'
            % (width, height, bits.encode()))


def xpm(width=WIDTH, height=HEIGHT):
    rows = ',\n'.join('"' + 'a' * width + '"' for _ in range(height))
    return ('/* XPM */\nstatic char *g[] = {\n"%d %d 1 1",\n"a c #c82814",\n%s\n};\n'
            % (width, height, rows)).encode()


def svg(width=WIDTH, height=HEIGHT):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">'
            '<rect width="%d" height="%d" fill="#c82814"/></svg>' % (width, height, width, height)).encode()


def _emf_record(kind, payload):
    return struct.pack('<II', kind, 8 + len(payload)) + payload


def emf(width=WIDTH, height=HEIGHT):
    bounds = struct.pack('<iiii', 0, 0, width - 1, height - 1)
    frame = struct.pack('<iiii', 0, 0, width * 26, height * 26)            # 0,01 мм при ~96 dpi
    eof = _emf_record(14, struct.pack('<III', 0, 16, 20))
    rect = _emf_record(43, struct.pack('<iiii', 0, 0, width, height))      # EMR_RECTANGLE
    header_size = 88
    header_body = (bounds + frame + b' EMF' + struct.pack('<IIIHH', 0x10000, 0, 3, 0, 0)
                   + struct.pack('<III', 0, 0, 0) + struct.pack('<ii', 1920, 1080) + struct.pack('<ii', 508, 286))
    total = header_size + len(rect) + len(eof)
    header_body = header_body[:44] + struct.pack('<I', total) + header_body[48:]
    header = struct.pack('<II', 1, header_size) + header_body
    return header + rect + eof


def wmf(width=WIDTH, height=HEIGHT):
    inch = 96
    placeable = struct.pack('<IHhhhhHI', 0x9AC6CDD7, 0, 0, 0, width, height, inch, 0)
    checksum = 0
    for (word,) in struct.iter_unpack('<H', placeable[:20]):
        checksum ^= word
    placeable += struct.pack('<H', checksum)
    records = struct.pack('<IHhh', 7, 0x041B, height, width)                # META_RECTANGLE: bottom, right, …
    records = struct.pack('<IHhhhh', 7, 0x041B, height, width, 0, 0)
    records += struct.pack('<IH', 3, 0)                                     # META_EOF
    words = (18 + len(records)) // 2
    header = struct.pack('<HHHIHIH', 1, 9, 0x0300, words, 0, 7, 0)
    return placeable + header + records


#: Формат → (сборщик, подсказка типа, расширение). png/apng/gif/jpeg пишет библиотека — их в таблице нет.
HANDMADE = {
    'bmp': (bmp, 'image/bmp', 'bmp'), 'dib': (dib, 'image/dib', 'dib'), 'tga': (tga, 'image/tga', 'tga'),
    'qoi': (qoi, 'image/qoi', 'qoi'), 'pnm': (pnm, 'image/pnm', 'ppm'), 'pcx': (pcx, 'image/pcx', 'pcx'),
    'ico': (ico, 'image/x-icon', 'ico'), 'tiff': (tiff, 'image/tiff', 'tif'), 'xbm': (xbm, 'image/x-xbitmap', 'xbm'),
    'xpm': (xpm, 'image/x-xpixmap', 'xpm'), 'svg': (svg, 'image/svg+xml', 'svg'), 'emf': (emf, 'image/emf', 'emf'),
    'wmf': (wmf, 'image/wmf', 'wmf'),
}
VECTOR = ('svg', 'emf', 'wmf')
