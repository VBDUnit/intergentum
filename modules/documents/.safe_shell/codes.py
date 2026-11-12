# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Команды SafeShell модуля кодов: qrencode и zbarimg — над microbarcode 1.0.0,
microqrdetect 1.1.0 и microimg 1.3.2.

**Маска** — Debian 12: qrencode 4.1.1 (libqrencode), zbarimg 0.23.93 (zbar, картинки читает
ImageMagick 6 — отсюда тексты ошибок `@ error/blob.c/...`). Вывод, коды выхода и тексты сняты
эталоном с настоящих утилит.

**qrencode.** Матрица — microbarcode; маска выбирается ОЦЕНКОЙ libqrencode (mask.c: N1=3,
N2=3, N3=40, N4=10, серии строки с пустой светлой серией в начале, формат в оценке), поэтому
символ совпадает с настоящим модуль в модуль, пока libqrencode не делит смешанную строку на
сегменты (microbarcode пишет строку одним режимом). Все форматы вывода — как в qrenc.c:
PNG (палитровый 1-бит, pHYs по -d) и PNG32 пишутся байт в байт как libpng; SVG (--rle,
--svg-path, --inline), EPS, XPM, ASCII(i), UTF8(i), ANSI, ANSI256, ANSIUTF8(i), ANSI256UTF8.

**zbarimg.** Чтение — microqrdetect.read_all; картинка — microimg (PNG, JPEG, GIF, BMP…).
Вывод `QR-Code:текст`, --raw, --polygon (углы в порядке zbar), --xml, -1, -q, -S, сводка и
предупреждение в stderr, коды 0 / 4 / 1.

**Кто что делает.**

    рабочий процесс   кодирование, рисование, декодирование картинок, поиск кодов
    сторона хозяина   только файлы: прочитать, сведения, записать
"""

from __future__ import annotations

import posixpath
import struct
import zlib

from safeshell.declaration import Flag, command, host, main
from safeshell.executor import CommandFailure


# ═════════════════════════ паспорт машины ═════════════════════════

ВЕРСИЯ_QRENCODE = "qrencode version 4.1.1\nCopyright (C) 2006-2017 Kentaro Fukuchi\n"
ВЕРСИЯ_ZBAR = "0.23.93\n"
ГДЕ_IM = {
    "open": "error/blob.c/OpenBlob/2964",
    "header": "error/txt.c/ReadTXTImage/451",
    "delegate": "error/constitute.c/ReadImage/581",
    "area": "error/cache.c/OpenPixelCache/4119",
}


# ═════════════════════════ рабочий процесс: библиотеки ═════════════════════════

def _mb():
    import microbarcode
    return microbarcode


def _qd():
    import microqrdetect
    return microqrdetect


def _mi():
    import microimg
    return microimg


# ═════════════════════════ сторона хозяина ═════════════════════════

class _Файлы:
    """Тонкая сторона хозяина. Только обращение наружу; пути — как написал агент."""

    @host("read")
    async def читать(self, access, пути):
        итог = []
        for путь in пути:
            try:
                св = access.info(путь)
                if св is None:
                    итог.append({"error": "missing"})
                elif св.get("directory"):
                    итог.append({"error": "directory"})
                else:
                    итог.append({"bytes": access.read(путь)})
            except FileNotFoundError:
                итог.append({"error": "missing"})
            except PermissionError:
                итог.append({"error": "denied"})
        return итог

    @host("write")
    async def записать(self, access, задания):
        итог = []
        for з in задания:
            try:
                access.write(з["path"], з["bytes"])
                итог.append(None)
            except PermissionError:
                итог.append("Permission denied")
            except FileNotFoundError:
                итог.append("No such file or directory")
            except (IsADirectoryError, NotADirectoryError) as e:
                итог.append("Is a directory" if isinstance(e, IsADirectoryError)
                            else "Not a directory")
        return итог


# ═════════════════════════ qrencode: матрица как у libqrencode ═════════════════════════

def _серии(линия):
    """Серии строки как Mask_calcRunLength: начало тёмным — пустая светлая серия −1, чтобы
    тёмные серии стояли на нечётных местах."""
    серии = [-1] if линия[0] else []
    серии.append(1)
    прежний = линия[0]
    for v in линия[1:]:
        if v != прежний:
            серии.append(1)
            прежний = v
        else:
            серии[-1] += 1
    return серии


def _n1n3(серии):
    штраф = 0
    n = len(серии)
    for i in range(n):
        if серии[i] >= 5:
            штраф += 3 + серии[i] - 5
        if i & 1 and 3 <= i < n - 2 and серии[i] % 3 == 0:
            f = серии[i] // 3
            if серии[i - 2] == f and серии[i - 1] == f and серии[i + 1] == f and \
                    серии[i + 2] == f:
                if i == 3 or серии[i - 3] >= 4 * f:
                    штраф += 40
                elif i + 4 >= n or серии[i + 3] >= 4 * f:
                    штраф += 40
    return штраф


def _штраф(м):
    """Mask_mask + Mask_evaluateSymbol libqrencode 4.1.1."""
    w = len(м)
    штраф = 0
    for y in range(1, w):
        верх, низ = м[y - 1], м[y]
        for x in range(1, w):
            a, b, c, d = низ[x], низ[x - 1], верх[x], верх[x - 1]
            if (a and b and c and d) or not (a or b or c or d):
                штраф += 3
    for ряд in м:
        штраф += _n1n3(_серии(ряд))
    for x in range(w):
        штраф += _n1n3(_серии([м[y][x] for y in range(w)]))
    тёмных = sum(sum(ряд) for ряд in м)
    w2 = w * w
    доля = (200 * тёмных + w2) // w2 // 2
    return штраф + (abs(доля - 50) // 5) * 10


class _Слишком(Exception):
    """Данные не помещаются в символ (ERANGE у libqrencode)."""


class _Память(Exception):
    """Организм либы выгорел (ENOMEM у libqrencode)."""


def _матрица_qrencode(данные, уровень, версия, режим):
    """Матрица без рамки: microbarcode, маска — по оценке libqrencode."""
    mb = _mb()
    try:
        # Строкой: так microbarcode выбирает режим (цифры, буквы, байты), как libqrencode.
        # Байтами он пишет всегда байтовый режим — это только для входа не в UTF-8.
        данные = данные.decode("utf-8")
    except UnicodeDecodeError:
        pass

    def код(маска, в):
        return mb.QRCode(данные, ecc=уровень, version=в, mode=режим, mask=маска)

    try:
        код(0, версия or None)
    except mb.CodeError:
        if not версия:
            raise _Слишком()
        try:
            код(0, None)                 # -v — нижняя граница, как у libqrencode
        except mb.CodeError:
            raise _Слишком()
        версия = None
    лучшая = None
    for маска in range(8):
        м = [[bool(к) for к in ряд] for ряд in код(маска, версия or None).matrix()]
        ш = _штраф(м)
        if лучшая is None or ш < лучшая[0]:
            лучшая = (ш, м)
    return лучшая[1]


# ═════════════════════════ qrencode: форматы вывода (qrenc.c) ═════════════════════════

def _чанк(вид, тело):
    return struct.pack(">I", len(тело)) + вид + тело + struct.pack(
        ">I", zlib.crc32(вид + тело) & 0xffffffff)


def _idat(сырые, стратегия):
    """Сжатие, как у libpng 1.6: окно ужимается под размер данных (png_deflate_claim),
    уровень 6, IDAT по 8192 байта."""
    окно = 15
    if len(сырые) <= 16384:
        половина = 1 << (окно - 1)
        while len(сырые) + 262 <= половина and окно > 9:
            половина >>= 1
            окно -= 1
    сжатие = zlib.compressobj(6, zlib.DEFLATED, окно, 8, стратегия)
    поток = сжатие.compress(bytes(сырые)) + сжатие.flush()
    return b"".join(_чанк(b"IDAT", поток[i:i + 8192]) for i in range(0, len(поток), 8192))


def _phys(dpi):
    на_метр = int(dpi * (100.0 / 2.54))
    return _чанк(b"pHYs", struct.pack(">IIB", на_метр, на_метр, 1))


def _png_палитра(м, размер, поле, тёмный, светлый, dpi):
    """PNG_TYPE: 1 бит на точку, палитра (тёмный, светлый) и tRNS — как пишет libpng."""
    n = len(м)
    сторона = (n + 2 * поле) * размер
    байт_в_строке = (сторона + 7) // 8
    пустая = b"\x00" + b"\xff" * байт_в_строке
    сырые = bytearray()
    for _ in range(поле * размер):
        сырые += пустая
    for ряд in м:
        строка = bytearray(b"\xff" * байт_в_строке)
        for x, к in enumerate(ряд):
            if к:
                for xx in range(размер):
                    точка = (поле + x) * размер + xx
                    строка[точка >> 3] &= ~(0x80 >> (точка & 7)) & 0xff
        for _ in range(размер):
            сырые += b"\x00" + строка
    for _ in range(поле * размер):
        сырые += пустая
    return (b"\x89PNG\r\n\x1a\n" +
            _чанк(b"IHDR", struct.pack(">IIBBBBB", сторона, сторона, 1, 3, 0, 0, 0)) +
            _чанк(b"PLTE", bytes(тёмный[:3]) + bytes(светлый[:3])) +
            _чанк(b"tRNS", bytes([тёмный[3], светлый[3]])) +
            _phys(dpi) + _idat(сырые, zlib.Z_DEFAULT_STRATEGY) + _чанк(b"IEND", b""))


def _фильтр_строки(строка, прежняя, bpp=4):
    """Адаптивный выбор фильтра libpng (минимум суммы |байт| со знаком)."""
    def мера(данные):
        return sum(v if v < 128 else 256 - v for v in данные)

    n = len(строка)
    варианты = [(0, bytes(строка))]
    sub = bytes((строка[i] - (строка[i - bpp] if i >= bpp else 0)) & 0xff for i in range(n))
    up = bytes((строка[i] - прежняя[i]) & 0xff for i in range(n))
    avg = bytes((строка[i] - (((строка[i - bpp] if i >= bpp else 0) + прежняя[i]) >> 1))
                & 0xff for i in range(n))

    def paeth(a, b, c):
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            return a
        return b if pb <= pc else c

    pth = bytes((строка[i] - paeth(строка[i - bpp] if i >= bpp else 0, прежняя[i],
                                   прежняя[i - bpp] if i >= bpp else 0)) & 0xff
                for i in range(n))
    варианты += [(1, sub), (2, up), (3, avg), (4, pth)]
    лучший = min(варианты, key=lambda в: мера(в[1]))
    return bytes([лучший[0]]) + лучший[1]


def _png32(м, размер, поле, тёмный, светлый, dpi):
    """PNG32_TYPE: RGBA 8 бит, фильтры строк — адаптивные, как у libpng."""
    n = len(м)
    сторона = (n + 2 * поле) * размер
    тём, свет = bytes(тёмный), bytes(светлый)
    пустая = свет * сторона
    строки = []
    for _ in range(поле * размер):
        строки.append(пустая)
    for ряд in м:
        строка = свет * (поле * размер) + b"".join(
            (тём if к else свет) * размер for к in ряд) + свет * (поле * размер)
        for _ in range(размер):
            строки.append(строка)
    for _ in range(поле * размер):
        строки.append(пустая)
    сырые = bytearray()
    прежняя = bytes(len(пустая))
    кэш = {}
    for строка in строки:
        ключ = (строка, прежняя)
        if ключ not in кэш:
            кэш[ключ] = _фильтр_строки(строка, прежняя)
        сырые += кэш[ключ]
        прежняя = строка
    return (b"\x89PNG\r\n\x1a\n" +
            _чанк(b"IHDR", struct.pack(">IIBBBBB", сторона, сторона, 8, 6, 0, 0, 0)) +
            _phys(dpi) + _idat(сырые, zlib.Z_FILTERED) + _чанк(b"IEND", b""))


def _svg(м, размер, поле, тёмный, светлый, dpi, rle, путь, встроенный):
    n = len(м)
    масштаб = dpi * (100.0 / 2.54) / 100.0
    сим = n + 2 * поле
    реальная = сим * размер
    fg = "%02x%02x%02x" % tuple(тёмный[:3])
    bg = "%02x%02x%02x" % tuple(светлый[:3])
    fg_о = тёмный[3] / 255.0
    bg_о = светлый[3] / 255.0
    ч = []
    if not встроенный:
        ч.append('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n')
    ч.append("<!-- Created with qrencode 4.1.1 (https://fukuchi.org/works/qrencode/index.html)"
             " -->\n")
    ч.append('<svg width="%.2fcm" height="%.2fcm" viewBox="0 0 %d %d" preserveAspectRatio='
             '"none" version="1.1" xmlns="http://www.w3.org/2000/svg">\n'
             % (реальная / масштаб, реальная / масштаб, сим, сим))
    ч.append('\t<g id="QRcode">\n')
    ч.append('\t\t<rect x="0" y="0" width="%d" height="%d" fill="#%s"' % (сим, сим, bg))
    if светлый[3] != 255:
        ч.append(' fill-opacity="%f"' % bg_о)
    ч.append("/>\n")
    if путь:
        ч.append('\t\t<path style="stroke:#%s' % fg)
        if тёмный[3] != 255:
            ч.append(";stroke-opacity:%f" % fg_о)
        ч.append('" transform="translate(%d,%d.5)" d="' % (поле, поле))
    else:
        ч.append('\t\t<g id="Pattern" transform="translate(%d,%d)">\n' % (поле, поле))

    def модули(x, y, ширина):
        if путь:
            ч.append("M%d,%dh%d" % (x, y, ширина))
        elif тёмный[3] != 255:
            ч.append('\t\t\t<rect x="%d" y="%d" width="%d" height="1" fill="#%s" '
                     'fill-opacity="%f"/>\n' % (x, y, ширина, fg, fg_о))
        else:
            ч.append('\t\t\t<rect x="%d" y="%d" width="%d" height="1" fill="#%s"/>\n'
                     % (x, y, ширина, fg))

    for y, ряд in enumerate(м):
        if not rle:
            for x, к in enumerate(ряд):
                if к:
                    модули(x, y, 1)
        else:
            перо, x0 = False, 0
            for x, к in enumerate(ряд):
                if not перо:
                    перо, x0 = к, x
                elif not к:
                    модули(x0, y, x - x0)
                    перо = False
            if перо:
                модули(x0, y, n - x0)
    ч.append('"/>\n' if путь else "\t\t</g>\n")
    ч.append("\t</g>\n</svg>\n")
    return "".join(ч).encode()


def _eps(м, размер, поле, тёмный, светлый):
    n = len(м)
    реальная = (n + 2 * поле) * размер
    ч = ["%%!PS-Adobe-2.0 EPSF-1.2\n%%%%BoundingBox: 0 0 %d %d\n%%%%Pages: 1 1\n"
         "%%%%EndComments\n" % (реальная, реальная),
         "/p { moveto 0 1 rlineto 1 0 rlineto 0 -1 rlineto fill } bind def\n",
         "gsave\n",
         "%f %f %f setrgbcolor\n" % tuple(c / 255.0 for c in светлый[:3]),
         "%d %d scale\n" % (реальная, реальная),
         "0 0 p\ngrestore\n",
         "%f %f %f setrgbcolor\n" % tuple(c / 255.0 for c in тёмный[:3]),
         "%d %d scale\n" % (размер, размер)]
    for y, ряд in enumerate(м):
        yy = поле + n - y - 1
        for x, к in enumerate(ряд):
            if к:
                ч.append("%d %d p " % (поле + x, yy))
    ч.append("\n%%EOF\n")
    return "".join(ч).encode()


def _xpm(м, размер, поле, тёмный, светлый):
    n = len(м)
    реальная = (n + 2 * поле) * размер
    край = поле * размер
    ч = ["/* XPM */\n", "static const char *const qrcode_xpm[] = {\n",
         "/* width height ncolors chars_per_pixel */\n",
         '"%d %d 2 1",\n' % (реальная, реальная), "/* colors */\n",
         '"F c #%02x%02x%02x",\n' % tuple(тёмный[:3]),
         '"B c #%02x%02x%02x",\n' % tuple(светлый[:3]), "/* pixels */\n"]
    пустая = "B" * реальная
    for _ in range(край):
        ч.append('"%s",\n' % пустая)
    поля = "B" * край
    for ряд in м:
        строка = поля + "".join(("F" if к else "B") * размер for к in ряд) + поля
        for _ in range(размер):
            ч.append('"%s",\n' % строка)
    for y in range(край):
        # как в qrenc.c: сравнение с size - 1, а не с краем
        ч.append('"%s"%s\n' % (пустая, "," if y < размер - 1 else "};"))
    return "".join(ч).encode()


def _ascii(м, поле, обратно):
    чёрный, белый = ("  ", "##") if обратно else ("##", "  ")
    n = len(м)
    ширина = (n + 2 * поле)
    ч = [белый * ширина + "\n" for _ in range(поле)]
    for ряд in м:
        ч.append(белый * поле + "".join(чёрный if к else белый for к in ряд) +
                 белый * поле + "\n")
    ч += [белый * ширина + "\n" for _ in range(поле)]
    return "".join(ч).encode()


def _utf8(м, поле, ansi, обратно):
    пусто, низ, верх, полный = " ", "▄", "▀", "█"
    if обратно:
        пусто, полный = полный, пусто
        низ, верх = верх, низ
    if ansi == 2:
        белый, сброс = "\033[38;5;231m\033[48;5;16m", "\033[0m"
    elif ansi:
        белый, сброс = "\033[40;37;1m", "\033[0m"
    else:
        белый, сброс = "", ""
    n = len(м)
    ширина = n + 2 * поле
    край = [белый + полный * ширина + сброс + "\n" for _ in range(поле // 2)]
    ч = list(край)
    for y in range(0, n, 2):
        р1 = м[y]
        р2 = м[y + 1] if y < n - 1 else None
        s = [белый, полный * поле]
        for x in range(n):
            вниз = р2 is not None and р2[x]
            if р1[x]:
                s.append(пусто if вниз else низ)
            elif вниз:
                s.append(верх)
            else:
                s.append(полный)
        s += [полный * поле, сброс, "\n"]
        ч.append("".join(s))
    ч += край
    return "".join(ч).encode()


def _ansi(м, поле, ansi256):
    if ansi256:
        белый, чёрный = "\033[48;5;231m", "\033[48;5;16m"
    else:
        белый, чёрный = "\033[47m", "\033[40m"
    n = len(м)
    ширина = n + 2 * поле
    край = белый + "  " * ширина + "\033[0m\n"
    ч = [край] * поле
    for ряд in м:
        s = [белый, "  " * поле]
        последний = 0
        for к in ряд:
            if к:
                if последний != 1:
                    s.append(чёрный)
                    последний = 1
            elif последний != 0:
                s.append(белый)
                последний = 0
            s.append("  ")
        if последний != 0:
            s.append(белый)
        s += ["  " * поле, "\033[0m\n"]
        ч.append("".join(s))
    ч += [край] * поле
    return "".join(ч).encode()


ТИПЫ_QRENCODE = ("PNG", "PNG32", "EPS", "SVG", "XPM", "ANSI", "ANSI256", "ASCII", "ASCIIi",
                 "UTF8", "UTF8i", "ANSIUTF8", "ANSIUTF8i", "ANSI256UTF8")

КРАТКАЯ_СПРАВКА = (
    ВЕРСИЯ_QRENCODE +
    "Usage: qrencode [-o FILENAME] [OPTION]... [STRING]\n"
    "Encode input data in a QR Code and save as a PNG or EPS image.\n\n"
    "  -h           display this message.\n"
    "  --help       display the usage of long options.\n"
    "  -o FILENAME  write image to FILENAME. If '-' is specified, the result\n"
    "               will be output to standard output.\n"
    "  -r FILENAME  read input data from FILENAME.\n"
    "  -s NUMBER    specify module size in dots (pixels). (default=3)\n"
    "  -l {LMQH}    specify error correction level from L (lowest) to H (highest).\n"
    "               (default=L)\n"
    "  -v NUMBER    specify the minimum version of the symbol. (default=auto)\n"
    "  -m NUMBER    specify the width of the margins. (default=4)\n"
    "  -d NUMBER    specify the DPI of the generated PNG. (default=72)\n"
    "  -t {PNG,PNG32,EPS,SVG,XPM,ANSI,ANSI256,ASCII,ASCIIi,UTF8,UTF8i,ANSIUTF8,ANSIUTF8i,"
    "ANSI256UTF8}\n"
    "               specify the type of the generated image. (default=PNG)\n"
    "  -k           assume that the input text contains kanji (shift-jis).\n"
    "  -c           encode lower-case alphabet characters in 8-bit mode. (default)\n"
    "  -i           ignore case distinctions and use only upper-case characters.\n"
    "  -8           encode entire data in 8-bit mode. -k, -c and -i will be ignored.\n"
    "  -V           display the version number and copyrights of the qrencode.\n"
    "  [STRING]     input data. If it is not specified, data will be taken from\n"
    "               standard input.\n\n"
    "  Try \"qrencode --help\" for more options.\n")


def _atoi(текст):
    """atoi из C: пробелы, знак, цифры; всё прочее — 0."""
    s = (текст or "").lstrip(" \t\n\r\f\v")
    знак = 1
    if s[:1] in "+-" and s[:1]:
        знак = -1 if s[0] == "-" else 1
        s = s[1:]
    цифры = ""
    for c in s:
        if not c.isdigit() or not c.isascii():
            break
        цифры += c
    return знак * int(цифры) if цифры else 0


def _цвет_qrencode(текст, что):
    s = текст or ""
    if len(s) not in (6, 8) or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise CommandFailure(1, "Invalid %s color value.\n" % что)
    ч = [int(s[i:i + 2], 16) for i in range(0, len(s), 2)]
    return ч + [255] if len(ч) == 3 else ч


@command(
    "qrencode",
    description="Encode text in a QR Code: qrencode -o qr.png 'text' writes a PNG; "
                "-t SVG, EPS, XPM, ASCII, UTF8 or ANSI for other kinds (to stdout without -o).",
    result_codes=(0,),
    flags=[
        Flag("-o", "--output", param="output", takes_value=True,
             description="Write the image to FILENAME; '-' writes to standard output"),
        Flag("-r", "--read-from", param="read_from", takes_value=True,
             description="Read input data from FILENAME"),
        Flag("-s", "--size", param="size", takes_value=True,
             description="Module size in dots (pixels), default 3"),
        Flag("-l", "--level", param="level", takes_value=True,
             description="Error correction level L, M, Q or H (default L)"),
        Flag("-v", "--symversion", param="symversion", takes_value=True,
             description="Minimum version of the symbol (1-40)"),
        Flag("-m", "--margin", param="margin", takes_value=True,
             description="Width of the margins in modules, default 4"),
        Flag("-d", "--dpi", param="dpi", takes_value=True,
             description="DPI of the generated PNG, default 72"),
        Flag("-t", "--type", param="type", takes_value=True,
             description="Image type: PNG, PNG32, EPS, SVG, XPM, ANSI, ANSI256, ASCII, "
                         "ASCIIi, UTF8, UTF8i, ANSIUTF8, ANSIUTF8i, ANSI256UTF8"),
        Flag("-k", "--kanji", param="kanji", description="Assume the input contains kanji"),
        Flag("-c", "--casesensitive", param="casesensitive",
             description="Encode lower-case letters in 8-bit mode (default)"),
        Flag("-i", "--ignorecase", param="ignorecase",
             description="Ignore case and use only upper-case characters"),
        Flag("-8", "--8bit", param="eightbit", description="Encode all data in 8-bit mode"),
        Flag("--rle", param="rle", description="Run-length encoding for SVG"),
        Flag("--svg-path", param="svg_path", description="One path for all modules in SVG"),
        Flag("--inline", param="inline", description="SVG without the XML tag"),
        Flag("--foreground", param="foreground", takes_value=True,
             description="Foreground colour RRGGBB[AA]"),
        Flag("--background", param="background", takes_value=True,
             description="Background colour RRGGBB[AA]"),
        Flag("--strict-version", param="strict_version",
             description="Fail instead of growing past the version given with -v"),
        Flag("-V", "--version", param="version", description="Show the version"),
        Flag("--verbose", param="verbose", description="Report the file and version on stderr"),
        Flag("-h", param="short_help", description="Short help"),
    ],
)
class Qrencode(_Файлы):
    @main
    async def run(self, ctx, *words, output=None, read_from=None, size=None, level=None,
                  symversion=None, margin=None, dpi=None, type=None, kanji=False,
                  casesensitive=False, ignorecase=False, eightbit=False, rle=False,
                  svg_path=False, inline=False, foreground=None, background=None,
                  strict_version=False, version=False, verbose=False, short_help=False):
        if short_help:
            ctx.write(КРАТКАЯ_СПРАВКА)
            return 0
        if version:
            ctx.write(ВЕРСИЯ_QRENCODE)
            return 0
        размер, поле, точек, версия, уровень = 3, 4, 72, 0, "L"
        if size is not None:
            размер = _atoi(size)
            if размер <= 0:
                raise CommandFailure(1, "Invalid size: %d\n" % размер)
        if symversion is not None:
            версия = _atoi(symversion)
            if версия < 0:
                raise CommandFailure(1, "Invalid version: %d\n" % версия)
            if версия > 40:
                raise CommandFailure(1, "Version number should be less or equal to 40.\n")
        if level is not None:
            уровень = {"l": "L", "m": "M", "q": "Q", "h": "H"}.get((level or " ")[0].lower())
            if уровень is None:
                raise CommandFailure(1, "Invalid level: %s\n" % level)
        if margin is not None:
            поле = _atoi(margin)
            if поле < 0:
                raise CommandFailure(1, "Invalid margin: %d\n" % поле)
        if dpi is not None:
            точек = _atoi(dpi)
            if точек < 0:
                raise CommandFailure(1, "Invalid DPI: %d\n" % точек)
        вид = "PNG"
        if type is not None:
            вид = next((т for т in ТИПЫ_QRENCODE if т.lower() == type.lower()), None)
            if вид is None:
                raise CommandFailure(1, "Invalid image type: %s\n" % type)
        тёмный = _цвет_qrencode(foreground, "foreground") if foreground is not None else \
            [0, 0, 0, 255]
        светлый = _цвет_qrencode(background, "background") if background is not None else \
            [255, 255, 255, 255]
        if not ctx.written:
            # без единого аргумента — справка, даже если вход пришёл по конвейеру (argc == 1)
            ctx.write_error(КРАТКАЯ_СПРАВКА)
            return 1
        if output is None and вид == "PNG":
            raise CommandFailure(1, "No output filename is given.\n")
        if words:
            данные = words[0].encode("utf-8")
            if not данные:
                raise CommandFailure(1, "Failed to encode the input data: Invalid argument\n")
        else:
            if read_from is not None:
                ответ = (await ctx.channel.call("read", [read_from]))[0]
                if "error" in ответ:
                    raise CommandFailure(1, "Cannot read input file %s.\n" % read_from)
                данные = bytes(ответ["bytes"])
            else:
                данные = bytes(ctx.data or b"")
            if not данные:
                raise CommandFailure(1, "No input data.\n")
        режим = None
        if eightbit:
            режим = "byte"
        elif ignorecase:
            данные = bytes(b - 32 if 97 <= b <= 122 else b for b in данные)
        mb = _mb()
        try:
            try:
                м = _матрица_qrencode(данные, уровень, версия, режим)
            except (mb.Exhausted, mb.Overload):
                raise _Память()
        except _Слишком:
            raise CommandFailure(1, "Failed to encode the input data: Input data too large\n")
        except _Память:
            raise CommandFailure(1, "Failed to encode the input data: Cannot allocate memory\n")
        if strict_version and версия and len(м) != 17 + 4 * версия:
            raise CommandFailure(1, "Failed to encode the input data: Input data too large\n")
        if вид == "PNG":
            итог = _png_палитра(м, размер, поле, тёмный, светлый, точек)
        elif вид == "PNG32":
            итог = _png32(м, размер, поле, тёмный, светлый, точек)
        elif вид == "SVG":
            итог = _svg(м, размер, поле, тёмный, светлый, точек, rle, svg_path,
                        inline)
        elif вид == "EPS":
            итог = _eps(м, размер, поле, тёмный, светлый)
        elif вид == "XPM":
            итог = _xpm(м, размер, поле, тёмный, светлый)
        elif вид in ("ASCII", "ASCIIi"):
            итог = _ascii(м, поле, вид == "ASCIIi")
        elif вид in ("ANSI", "ANSI256"):
            итог = _ansi(м, поле, вид == "ANSI256")
        else:
            ansi = {"UTF8": 0, "UTF8i": 0, "ANSIUTF8": 1, "ANSIUTF8i": 1, "ANSI256UTF8": 2}[вид]
            итог = _utf8(м, поле, ansi, вид.endswith("i"))
        if output is None or output == "-":
            ctx.write(итог)
        else:
            беда = (await ctx.channel.call("write", [{"path": output, "bytes": итог}]))[0]
            if беда:
                raise CommandFailure(1, "Failed to create file: %s\n%s\n" % (output, беда))
        if verbose:
            ctx.write_error("File: %s, Version: %d\n" % (
                output if output is not None else "(stdout)", (len(м) - 17) // 4))
        return 0


# ═════════════════════════ zbarimg ═════════════════════════

СПРАВКА_ZBARIMG = (
    "usage: zbarimg [options] <image>...\n\n"
    "scan and decode bar codes from one or more image files\n\n"
    "options:\n"
    "    -h, --help      display this help text\n"
    "    --version       display version information and exit\n"
    "    --polygon       output points delimiting code zone with decoded symbol data\n"
    "    -q, --quiet     minimal output, only print decoded symbol data\n"
    "    -v, --verbose   increase debug output level\n"
    "    --verbose=N     set specific debug output level\n"
    "    -d, --display   enable display of following images to the screen\n"
    "    -D, --nodisplay disable display of following images (default)\n"
    "    --xml, --noxml  enable/disable XML output format\n"
    "    --raw           output decoded symbol data without converting charsets\n"
    "    -1, --oneshot   exit after scanning one bar code\n"
    "    -S<CONFIG>[=<VALUE>], --set <CONFIG>[=<VALUE>]\n"
    "                    set decoder/scanner <CONFIG> to <VALUE> (or 1)\n\n"
    "    --nodbus        disable dbus message\n")

ПРЕДУПРЕЖДЕНИЕ_ZBARIMG = (
    "\nWARNING: barcode data was not detected in some image(s)\n"
    "Things to check:\n"
    "  - is the barcode type supported? Currently supported symbologies are:\n"
    "\t. EAN/UPC (EAN-13, EAN-8, EAN-2, EAN-5, UPC-A, UPC-E, ISBN-10, ISBN-13)\n"
    "\t. DataBar, DataBar Expanded\n"
    "\t. Code 128\n"
    "\t. Code 93\n"
    "\t. Code 39\n"
    "\t. Codabar\n"
    "\t. Interleaved 2 of 5\n"
    "\t. QR code\n"
    "\t. SQ code\n"
    "  - is the barcode large enough in the image?\n"
    "  - is the barcode mostly in focus?\n"
    "  - is there sufficient contrast/illumination?\n"
    "  - If the symbol is split in several barcodes, are they combined in one image?\n"
    "  - Did you enable the barcode type?\n"
    "    some EAN/UPC codes are disabled by default. To enable all, use:\n"
    "    $ zbarimg -S*.enable <files>\n"
    "    Please also notice that some variants take precedence over others.\n"
    "    Due to that, if you want, for example, ISBN-10, you should do:\n"
    "    $ zbarimg -Sisbn10.enable <files>\n\n")

СИМВОЛИКИ_ZBAR = {"ean13", "ean8", "ean2", "ean5", "upca", "upce", "isbn10", "isbn13",
                  "databar", "databar-exp", "code128", "code93", "code39", "codabar", "i25",
                  "qrcode", "sqcode", "pdf417", "*"}
НАСТРОЙКИ_ZBAR = {"enable", "disable", "add-check", "emit-check", "ascii", "binary",
                  "min-length", "max-length", "uncertainty", "position", "test-inverted",
                  "x-density", "y-density"}


def _настройка_zbar(текст, включён_qr):
    """-S[символика.]настройка[=значение] → включён ли QR после неё; None — неверная."""
    имя, _, значение = текст.partition("=")
    символика, точка, настройка = имя.rpartition(".")
    if not точка:
        символика, настройка = "*", имя
    настройка = {"en": "enable", "disable": "disable"}.get(настройка, настройка)
    if символика not in СИМВОЛИКИ_ZBAR or настройка not in НАСТРОЙКИ_ZBAR:
        return None
    if значение and not значение.lstrip("-").isdigit():
        return None
    вкл = int(значение) if значение else 1
    if символика in ("qrcode", "*"):
        if настройка == "enable":
            return bool(вкл)
        if настройка == "disable":
            return not вкл
    return включён_qr


def _ориентация(углы):
    """Сторона TL→TR: куда смотрит верх кода — UP, RIGHT, DOWN, LEFT (как у zbar)."""
    (x0, y0), (x1, y1) = углы[0], углы[1]
    dx, dy = x1 - x0, y1 - y0
    if abs(dx) >= abs(dy):
        return "UP" if dx > 0 else "DOWN"
    return "RIGHT" if dy > 0 else "LEFT"


def _точки(углы):
    """Углы microqrdetect (TL, TR, BR, BL) → многоугольник zbar (TL, BL, BR, TR)."""
    tl, tr, br, bl = углы
    return [(int(round(x)), int(round(y))) for x, y in (tl, bl, br, tr)]


def _прочесть_картинку(данные, имя):
    """Байты файла → (bgr8, ш, в) или текст ошибки ImageMagick."""
    mi = _mi()
    try:
        вид = mi.sniff(данные)
    except Exception:                                          # noqa: BLE001
        вид = None
    расш = posixpath.splitext(имя)[1][1:]
    if вид is None:
        if расш.lower() == "txt":
            return "improper image header `%s' @ %s" % (имя, ГДЕ_IM["header"])
        return "no decode delegate for this image format `%s' @ %s" % (
            расш.upper(), ГДЕ_IM["delegate"])
    try:
        кадр = mi.decode(данные).frames[0]
        кадр = mi.convert(кадр, "bgr8")
    except Exception as e:                                     # noqa: BLE001
        if isinstance(e, getattr(mi, "LimitExceededError", ())):
            # огромное гасит организм либы; ImageMagick отвечает так же
            return "cache resources exhausted `%s' @ %s" % (имя, ГДЕ_IM["area"])
        return "improper image header `%s' @ %s" % (имя, ГДЕ_IM["delegate"])
    return bytes(кадр.data), кадр.width, кадр.height


@command(
    "zbarimg",
    description="Scan and decode bar codes from image files: zbarimg photo.jpg prints "
                "QR-Code:text for each code found; -q for data only, --raw, --xml, --polygon.",
    result_codes=(0, 1, 4),
    flags=[
        Flag("--version", param="version", description="Show the version"),
        Flag("--polygon", param="polygon", description="Print the corner points of each code"),
        Flag("-q", "--quiet", param="quiet", description="Only print decoded data"),
        Flag("-v", "--verbose", param="verbose", description="More debug output"),
        Flag("-d", "--display", param="display", description="Show images on the screen"),
        Flag("-D", "--nodisplay", param="nodisplay", description="Do not show images (default)"),
        Flag("--xml", param="xml", description="XML output"),
        Flag("--noxml", param="noxml", description="Plain output (default)"),
        Flag("--raw", param="raw", description="Data without the symbology prefix"),
        Flag("-1", "--oneshot", param="oneshot", description="Stop after the first code"),
        Flag("-S", "--set", param="set", takes_value=True, repeatable=True,
             description="Decoder setting, such as -Sdisable -Sqrcode.enable"),
        Flag("--nodbus", param="nodbus", description="Disable the dbus message"),
    ],
)
class Zbarimg(_Файлы):
    @main
    async def run(self, ctx, *files, version=False, polygon=False, quiet=False,
                  verbose=False, display=False, nodisplay=False, xml=False, noxml=False,
                  raw=False, oneshot=False, set=None, nodbus=False):
        if version:
            ctx.write(ВЕРСИЯ_ZBAR)
            return 0
        включён_qr = True
        двоичный = False
        for настройка in (set or []):
            имя = настройка.partition("=")[0]
            if имя in ("binary", "qrcode.binary", "*.binary"):
                двоичный = настройка.partition("=")[2] not in ("0",)
            итог = _настройка_zbar(настройка, включён_qr)
            if итог is None:
                raise CommandFailure(1, "ERROR: invalid configuration setting: %s\n\n%s"
                                     % (настройка, СПРАВКА_ZBARIMG))
            включён_qr = итог
        if not files:
            raise CommandFailure(1, "ERROR: specify image file(s) to scan\n\n" +
                                 СПРАВКА_ZBARIMG)
        if display:
            raise CommandFailure(1, "ERROR: zbar processor in _zbar_processor_open():\n"
                                    "    X11 display error: unable to open X display\n")
        xml = xml and not noxml
        qd = _qd()
        найдено_всего = 0
        картинок = 0
        без_кода = False
        вывод = []
        if xml:
            вывод.append("<barcodes xmlns='http://zbar.sourceforge.net/2008/barcode'>\n")

        def сдать():
            if xml:
                вывод.append("</barcodes>\n")
            ctx.write("".join(вывод).encode("utf-8"))

        for имя in files:
            ответ = (await ctx.channel.call("read", [имя]))[0]
            if "error" in ответ:
                if ответ["error"] == "directory":
                    текст = "no decode delegate for this image format `' @ %s" % \
                        ГДЕ_IM["delegate"]
                else:
                    причина = "Permission denied" if ответ["error"] == "denied" else \
                        "No such file or directory"
                    текст = "unable to open image `%s': %s @ %s" % (имя, причина, ГДЕ_IM["open"])
                ctx.write("".join(вывод).encode("utf-8"))
                ctx.write_error("ERROR: %s\n" % текст)
                return 1
            картинка = _прочесть_картинку(bytes(ответ["bytes"]), имя)
            if isinstance(картинка, str):
                ctx.write("".join(вывод).encode("utf-8"))
                ctx.write_error("ERROR: %s\n" % картинка)
                return 1
            данные, ш, в = картинка
            картинок += 1
            коды = []
            if включён_qr:
                try:
                    коды = list(qd.read_all(данные, ш, в, fmt="bgr8"))
                except (qd.Exhausted, qd.Overload):
                    ctx.write("".join(вывод).encode("utf-8"))
                    ctx.write_error("ERROR: cache resources exhausted `%s' @ %s\n"
                                    % (имя, ГДЕ_IM["area"]))
                    return 1
                коды.sort(key=lambda к: (к.box[1], к.box[0]))
            if oneshot:
                коды = коды[:1]
            if xml:
                вывод.append("<source href='%s'>\n" % имя)
                if коды:
                    вывод.append("<index num='0'>\n")
            for к in коды:
                точки = " ".join("%+d,%+d" % т for т in _точки(к.corners))
                текст = к.text
                if xml:
                    вывод.append("<symbol type='QR-Code' quality='1' orientation='%s'>"
                                 "<polygon points='%s'/><data><![CDATA[%s]]></data></symbol>\n"
                                 % (_ориентация(к.corners), точки, текст))
                elif двоичный:
                    вывод.append(текст)     # binary: данные как есть, без приставки и перевода
                else:
                    приставка = "" if raw else "QR-Code:"
                    if polygon:
                        приставка += точки + ":"
                    вывод.append(приставка + текст + "\n")
            if xml:
                if коды:
                    вывод.append("</index>\n")
                вывод.append("</source>\n")
            найдено_всего += len(коды)
            if not коды:
                без_кода = True
            if oneshot and коды:
                break
        сдать()
        if not quiet and not xml:
            # Время — внешний мир, его даёт только хозяин, а методам @host двери с часами
            # движок не передаёт. Поэтому без замера: «0», как у zbarimg на быстром прогоне.
            ctx.write_error("scanned %d barcode symbols from %d images in 0 seconds\n\n"
                            % (найдено_всего, картинок))
            if без_кода:
                ctx.write_error(ПРЕДУПРЕЖДЕНИЕ_ZBARIMG)
        return 4 if без_кода else 0


# ═════════════════════════ версии и справки ═════════════════════════

# Первое, чем модель проверяет утилиту, — `-version`, `--help`, `-list format` (трасса
# модулей 09.11): отказ на них она читает как «утилиты нет». Ответы сняты с настоящих
# утилит; справка — только по флагам, которые у команды есть. Обработка — обёрткой
# главного метода: флаги добавляются к объявлению, ответ уходит до разбора остального.
#
# Правило: формы флага; out/err — тексты; код; «одна» — только если других слов нет
# (`unzip -v` без архива — версия, с архивом — подробный список); пустые формы — команда
# без единого слова; «значение» — флаг со значением (`-list format`).

import inspect as _inspect_спр

from safeshell.declaration import Flag as _Flag_спр, declaration_of as _объявление_спр


def _ответ_справки(ctx, правило, значение=None):
    out, err, код = правило["out"], правило["err"], правило["код"]
    if правило.get("значение") is not None:
        if (значение or "").lower() == правило["значение"]:
            out = _ТЕКСТЫ_СПРАВОК.get("список", "")
        else:
            прог = _ПРЕФИКСЫ_СПРАВОК.get(правило["команда"], правило["команда"])
            известные = ("color", "configure", "delegate", "font", "format", "magic",
                         "module", "resource", "type")
            if (значение or "").lower() in известные:
                err = "%s: list type `%s' is not available; available: format\n" % (прог, значение)
            else:
                err = "%s: unrecognized list type `%s' @ error/%s.c/%sImageCommand/%s.\n" % (
                    прог, значение, правило["команда"], правило["команда"].capitalize(),
                    {"convert": 1979, "identify": 719}.get(правило["команда"], 0))
            out, код = "", 1
    if out:
        ctx.write(out)
    if err:
        ctx.write_error(_ТЕКСТЫ_СПРАВОК.get(err, err))
    return код


def _справки(cls, правила):
    д = _объявление_спр(cls)
    занятые = set(д.supported_forms())
    новые = []
    for i, пр in enumerate(правила):
        свои = [ф for ф in пр["формы"] if ф not in занятые]
        if свои:
            занятые.update(свои)
            новые.append(_Flag_спр(*свои, param="_спр%d" % i,
                                   takes_value=пр.get("значение") is not None,
                                   description=("Print version information" if any(
                                       "ver" in ф for ф in свои) else "Print help")))
    оригинал = д.main
    имена = [ф.param for ф in новые]

    async def главный(self, ctx, *слова, **kw):
        for имя in имена:
            kw.pop(имя, None)
        написано = [с for с in ctx.written if с.kind in ("flag", "plain")]
        for пр in правила:
            if not пр["формы"]:
                if not написано:
                    return _ответ_справки(ctx, пр)
                continue
            for i, с in enumerate(ctx.written):
                if с.kind == "flag" and с.text in пр["формы"]:
                    if пр["одна"] and len(написано) != 1:
                        break
                    значение = None
                    if i + 1 < len(ctx.written) and ctx.written[i + 1].kind == "value":
                        значение = ctx.written[i + 1].text
                    return _ответ_справки(ctx, пр, значение)
        итог = оригинал(self, ctx, *слова, **kw)
        if _inspect_спр.isawaitable(итог):
            итог = await итог
        return итог

    подпись = _inspect_спр.signature(оригинал)
    параметры = list(подпись.parameters.values())
    хвост = [п for п in параметры if п.kind is _inspect_спр.Parameter.VAR_KEYWORD]
    параметры = [п for п in параметры if п.kind is not _inspect_спр.Parameter.VAR_KEYWORD]
    параметры += [_inspect_спр.Parameter(имя, _inspect_спр.Parameter.KEYWORD_ONLY, default=None)
                  for имя in имена] + хвост
    главный.__signature__ = подпись.replace(parameters=параметры)
    главный.__name__ = оригинал.__name__
    главный.__safeshell_main__ = True
    setattr(cls, оригинал.__name__, главный)
    д.main = главный
    д.flags = tuple(д.flags) + tuple(новые)
    д.result_codes = frozenset(д.result_codes) | {пр["код"] for пр in правила} | (
        {1} if any(пр.get("значение") is not None for пр in правила) else set())


def _приложить_справки():
    for значение in list(globals().values()):
        if isinstance(значение, type):
            д = _объявление_спр(значение)
            if д is not None and д.cls is значение and д.name in _СПРАВКИ:
                правила = [dict(пр, команда=д.name) for пр in _СПРАВКИ[д.name]]
                _справки(значение, правила)

_СПРАВКИ = {'zbarimg': [{'формы': ['-h', '--help'],
              'out': 'usage: zbarimg [options] <image>...\n'
                     '\n'
                     'scan and decode bar codes from one or more image files\n'
                     '\n'
                     'options:\n'
                     '    -h, --help      display this help text\n'
                     '    --version       display version information and exit\n'
                     '    --polygon       output points delimiting code zone with decoded symbol '
                     'data\n'
                     '    -q, --quiet     minimal output, only print decoded symbol data\n'
                     '    -v, --verbose   increase debug output level\n'
                     '    --verbose=N     set specific debug output level\n'
                     '    -d, --display   enable display of following images to the screen\n'
                     '    -D, --nodisplay disable display of following images (default)\n'
                     '    --xml, --noxml  enable/disable XML output format\n'
                     '    --raw           output decoded symbol data without converting charsets\n'
                     '    -1, --oneshot   exit after scanning one bar code\n'
                     '    -S<CONFIG>[=<VALUE>], --set <CONFIG>[=<VALUE>]\n'
                     '                    set decoder/scanner <CONFIG> to <VALUE> (or 1)\n'
                     '\n'
                     '    --nodbus        disable dbus message\n',
              'err': '',
              'код': 0,
              'одна': False,
              'значение': None},
             {'формы': [],
              'out': '',
              'err': 'ERROR: specify image file(s) to scan\n'
                     '\n'
                     'usage: zbarimg [options] <image>...\n'
                     '\n'
                     'scan and decode bar codes from one or more image files\n'
                     '\n'
                     'options:\n'
                     '    -h, --help      display this help text\n'
                     '    --version       display version information and exit\n'
                     '    --polygon       output points delimiting code zone with decoded symbol '
                     'data\n'
                     '    -q, --quiet     minimal output, only print decoded symbol data\n'
                     '    -v, --verbose   increase debug output level\n'
                     '    --verbose=N     set specific debug output level\n'
                     '    -d, --display   enable display of following images to the screen\n'
                     '    -D, --nodisplay disable display of following images (default)\n'
                     '    --xml, --noxml  enable/disable XML output format\n'
                     '    --raw           output decoded symbol data without converting charsets\n'
                     '    -1, --oneshot   exit after scanning one bar code\n'
                     '    -S<CONFIG>[=<VALUE>], --set <CONFIG>[=<VALUE>]\n'
                     '                    set decoder/scanner <CONFIG> to <VALUE> (or 1)\n'
                     '\n'
                     '    --nodbus        disable dbus message\n',
              'код': 1,
              'одна': True,
              'значение': None}],
 'qrencode': [{'формы': ['--help'],
               'out': 'qrencode version 4.1.1\n'
                      'Copyright (C) 2006-2017 Kentaro Fukuchi\n'
                      'Usage: qrencode [-o FILENAME] [OPTION]... [STRING]\n'
                      'Encode input data in a QR Code and save as a PNG or EPS image.\n'
                      '\n'
                      '  -h, --help   display the help message. -h displays only the help of '
                      'short\n'
                      '               options.\n'
                      '\n'
                      '  -o FILENAME, --output=FILENAME\n'
                      "               write image to FILENAME. If '-' is specified, the result\n"
                      '               will be output to standard output. If -S is given, '
                      'structured\n'
                      '               symbols are written to FILENAME-01.png, FILENAME-02.png, '
                      '...\n'
                      '               (suffix is removed from FILENAME, if specified)\n'
                      '\n'
                      '  -r FILENAME, --read-from=FILENAME\n'
                      '               read input data from FILENAME.\n'
                      '\n'
                      '  -s NUMBER, --size=NUMBER\n'
                      '               specify module size in dots (pixels). (default=3)\n'
                      '\n'
                      '  -l {LMQH}, --level={LMQH}\n'
                      '               specify error correction level from L (lowest) to H '
                      '(highest).\n'
                      '               (default=L)\n'
                      '\n'
                      '  -v NUMBER, --symversion=NUMBER\n'
                      '               specify the minimum version of the symbol. See SYMBOL '
                      'VERSIONS\n'
                      '               for more information. (default=auto)\n'
                      '\n'
                      '  -m NUMBER, --margin=NUMBER\n'
                      '               specify the width of the margins. (default=4 (2 for Micro '
                      'QR)))\n'
                      '\n'
                      '  -d NUMBER, --dpi=NUMBER\n'
                      '               specify the DPI of the generated PNG. (default=72)\n'
                      '\n'
                      '  -t '
                      '{PNG,PNG32,EPS,SVG,XPM,ANSI,ANSI256,ASCII,ASCIIi,UTF8,UTF8i,ANSIUTF8,ANSIUTF8i,ANSI256UTF8},\n'
                      '  '
                      '--type={PNG,PNG32,EPS,SVG,XPM,ANSI,ANSI256,ASCII,ASCIIi,UTF8,UTF8i,ANSIUTF8,ANSIUTF8i,ANSI256UTF8}\n'
                      '               specify the type of the generated image. (default=PNG)\n'
                      '\n'
                      '  -k, --kanji  assume that the input text contains kanji (shift-jis).\n'
                      '\n'
                      '  -c, --casesensitive\n'
                      '               encode lower-case alphabet characters in 8-bit mode. '
                      '(default)\n'
                      '\n'
                      '  -i, --ignorecase\n'
                      '               ignore case distinctions and use only upper-case '
                      'characters.\n'
                      '\n'
                      '  -8, --8bit   encode entire data in 8-bit mode. -k, -c and -i will be '
                      'ignored.\n'
                      '\n'
                      '      --rle    enable run-length encoding for SVG.\n'
                      '\n'
                      '      --svg-path\n'
                      '               use single path to draw modules for SVG.\n'
                      '\n'
                      '      --inline only useful for SVG output, generates an SVG without the XML '
                      'tag.\n'
                      '\n'
                      '      --foreground=RRGGBB[AA]\n'
                      '      --background=RRGGBB[AA]\n'
                      '               specify foreground/background color in hexadecimal '
                      'notation.\n'
                      '               6-digit (RGB) or 8-digit (RGBA) form are supported.\n'
                      '               Color output support available only in PNG, EPS and SVG.\n'
                      '\n'
                      '      --strict-version\n'
                      '               disable automatic version number adjustment. If the input '
                      'data is\n'
                      '               too large for the specified version, the program exits with '
                      'the\n'
                      '               code of 1.\n'
                      '\n'
                      '  -V, --version\n'
                      '               display the version number and copyrights of the qrencode.\n'
                      '\n'
                      '      --verbose\n'
                      '               display verbose information to stderr.\n'
                      '\n'
                      '  [STRING]     input data. If it is not specified, data will be taken from\n'
                      '               standard input.\n'
                      '\n'
                      'SYMBOL VERSIONS\n'
                      '               The symbol versions of QR Code range from Version 1 to '
                      'Version\n'
                      '               40. Each version has a different module configuration or '
                      'number\n'
                      '               of modules, ranging from Version 1 (21 x 21 modules) up to\n'
                      '               Version 40 (177 x 177 modules). Each higher version number\n'
                      '               comprises 4 additional modules per side by default. See\n'
                      '               http://www.qrcode.com/en/about/version.html for a detailed\n'
                      '               version list.\n',
               'err': '',
               'код': 0,
               'одна': False,
               'значение': None}]}

_ТЕКСТЫ_СПРАВОК = {}
_ПРЕФИКСЫ_СПРАВОК = {}

_приложить_справки()
# ═════════════════════════ конец: версии и справки ═════════════════════════
