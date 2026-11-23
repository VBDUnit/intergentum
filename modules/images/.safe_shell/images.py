# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Команды SafeShell модуля картинок над microimg.

`mogrify` нет намеренно: он правит файлы на месте, а файлы часто — вложения ленты, и ошибку
агента не отменить. `magick` нет, как в Debian 12 (IM 6). Без них — «command not found».

**Маска** — ImageMagick 6 в Debian (`convert-im6.q16:` в текстах ошибок), librsvg.
Формы — из согласованной таблицы (`СОГЛАСОВАНИЕ_команды_microimg.md`) и опроса моделей;
вывод, коды, тексты ошибок сняты эталоном с настоящих утилит. Строки версий — в ПАСПОРТЕ.

**Кто что делает.**

    рабочий процесс   разбор строки ImageMagick, декодирование, обработка, кодирование
    сторона хозяина   только файлы: прочитать, сведения, записать, обойти

**`convert` — интерпретатор.** У ImageMagick это язык, а не набор флагов: настройки
(`-fill`, `-gravity`, `-pointsize`…) копятся, операторы (`-resize`, `-crop`…) применяются
ко ВСЕМУ списку картинок, последовательности (`-append`, `-composite`) сливают список,
последнее слово — выход. Порядок берётся из `ctx.written`: разобранные флаги порядка не
хранят. Всё, что не объявлено, отвечает движок отказом на незнакомый флаг.

**Чего нет в microimg — нет и здесь**: запись WebP/BMP/TIFF (`no encode delegate`), PDF
(политика безопасности, как в Ubuntu — PDF у модуля документов), `-fx`, `-distort`,
`-modulate`. Это поведение бедной сборки, а не оговорка.
"""

from __future__ import annotations

import posixpath
import re

from safeshell.declaration import Flag, command, host, main
from safeshell.executor import CommandFailure


# ═════════════════════════ паспорт машины ═════════════════════════

ВЕРСИЯ_IM = "Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 https://legacy.imagemagick.org"
ВЕРСИЯ_APNGASM = "APNG Assembler 2.91"
ВЕРСИЯ_APNGDIS = "APNG Disassembler 2.9"
ВЕРСИЯ_JP2A = ("jp2a 1.1.1\nCopyright 2006-2016 Christian Stigen Larsen\nand 2020 Christoph Raitzig\n"
               "Distributed under the GNU General Public License (GPL) v2.\n")
ПРЕФИКС = {"convert": "convert-im6.q16", "identify": "identify-im6.q16",
           "compare": "compare-im6.q16",
           "montage": "montage-im6.q16", "composite": "composite-im6.q16"}


# ═════════════════════════ рабочий процесс: библиотека ═════════════════════════

def _mi():
    """microimg — в рабочем процессе. `lib/` модуля кладёт в путь импорта воркер оболочки."""
    import microimg
    return microimg


# ═════════════════════════ настройки модуля ═════════════════════════

def _настройка_модуля(раздел, ключ, по_умолчанию):
    """ЕДИНСТВЕННОЕ место, откуда читаются настройки модуля изображений
    (`modules/images/settings.toml`). Канон v26.112–113: в воркер оболочки их отдаёт модуль
    `provider_settings` — словарь секций; нет поставщика — `{}`.

    Нет самого модуля `provider_settings` (ImportError) — значение по умолчанию. Читается при
    каждом обращении: оператор сменил настройку — новый воркер видит новое значение."""
    try:
        import provider_settings
    except ImportError:
        return по_умолчанию
    секции = provider_settings.get("images")
    секция = секции.get(раздел, {}) if isinstance(секции, dict) else {}
    return секция.get(ключ, по_умолчанию) if isinstance(секция, dict) else по_умолчанию


def _автоповорот():
    """Выпрямлять ли снимок по пометке EXIF при декодировании. По умолчанию — да (решение
    владельца, п. 16): модели забывают про пометку и получают фото боком."""
    return bool(_настройка_модуля("decode", "auto_orient", True))


# ═════════════════════════ ориентация EXIF ═════════════════════════

# Значение тега 0x0112 → имя ImageMagick (identify -verbose, %[orientation]).
ОРИЕНТАЦИЯ_IM = {1: "TopLeft", 2: "TopRight", 3: "BottomRight", 4: "BottomLeft",
                 5: "LeftTop", 6: "RightTop", 7: "RightBottom", 8: "LeftBottom"}

def _ориентация(кадр):
    """Пометка EXIF кадра (1…8) или None. Либа кладёт её в format_details (mappingproxy)."""
    детали = getattr(кадр, "format_details", None) or {}
    о = детали.get("exif_orientation") if hasattr(детали, "get") else None
    return о if о in ОРИЕНТАЦИЯ_IM else None


def _выпрямить(кадр, о):
    """Кадр по пометке о → прямой кадр (`microimg.upright`, таблица Pillow `exif_transpose`).
    Без пометки или при 1 — тот же кадр."""
    if о not in ОРИЕНТАЦИЯ_IM or о == 1:
        return кадр
    return _mi().upright(кадр, о)


class Отказ(Exception):
    """Отказ ImageMagick: текст ошибки и код. Ловится на верхнем уровне команды."""

    def __init__(self, текст, код=1):
        super().__init__(текст)
        self.текст = текст
        self.код = код


def _ошибка(прог, что, аргумент, где):
    return "%s: %s `%s' @ %s.\n" % (ПРЕФИКС[прог], что, аргумент, где)


ГДЕ = {
    "open": "error/blob.c/OpenBlob/2964",
    "header": "error/txt.c/ReadTXTImage/451",
    "decode": "error/constitute.c/ReadImage/581",
    "area": "error/cache.c/OpenPixelCache/4119",
    "encode": "error/constitute.c/WriteImage/1272",
    "policy": "error/constitute.c/IsCoderAuthorized/427",
    "noimages": "error/convert.c/ConvertImageCommand/3234",
    "missing": "error/convert.c/ConvertImageCommand/3231",
    "geometry": "error/geometry.c/ParseGeometry/1294",
    "color": "error/color.c/QueryColorCompliance/2802",
    "option": "error/convert.c/ConvertImageCommand/2432",
    "write": "error/blob.c/OpenBlob/2964",
    "writepng": "error/png.c/MagickPNGErrorHandler/1643",
    "size": "error/compare.c/CompareImagesCommand/1080",
}


# ═════════════════════════ цвета ═════════════════════════

# Имена цветов ImageMagick 6.9 (`convert -list color`): при повторе имени — первое
# вхождение, как в IM (SVG раньше X11: gray = 7e7e7e, а grey = bebebe).
_ИМЕНА_ЦВЕТОВ = (
    "aliceblue f0f8ff antiquewhite faebd7 antiquewhite1 ffefdb antiquewhite2 eedfcc antiquewhite3 "
    "cdc0b0 antiquewhite4 8b8378 aqua 00ffff aquamarine 7fffd4 aquamarine1 7fffd4 aquamarine2 "
    "76eec6 aquamarine3 66cdaa aquamarine4 458b74 azure f0ffff azure1 f0ffff azure2 e0eeee azure3 "
    "c1cdcd azure4 838b8b beige f5f5dc bisque ffe4c4 bisque1 ffe4c4 bisque2 eed5b7 bisque3 cdb79e "
    "bisque4 8b7d6b black 000000 blanchedalmond ffebcd blue 0000ff blue1 0000ff blue2 0000ee "
    "blue3 0000cd blue4 00008b blueviolet 8a2be2 brown a52a2a brown1 ff4040 brown2 ee3b3b brown3 "
    "cd3333 brown4 8b2323 burlywood deb887 burlywood1 ffd39b burlywood2 eec591 burlywood3 cdaa7d "
    "burlywood4 8b7355 cadetblue 5f9ea0 cadetblue1 98f5ff cadetblue2 8ee5ee cadetblue3 7ac5cd "
    "cadetblue4 53868b chartreuse 7fff00 chartreuse1 7fff00 chartreuse2 76ee00 chartreuse3 66cd00 "
    "chartreuse4 458b00 chocolate d2691e chocolate1 ff7f24 chocolate2 ee7621 chocolate3 cd661d "
    "chocolate4 8b4513 coral ff7f50 coral1 ff7256 coral2 ee6a50 coral3 cd5b45 coral4 8b3e2f "
    "cornflowerblue 6495ed cornsilk fff8dc cornsilk1 fff8dc cornsilk2 eee8cd cornsilk3 cdc8b1 "
    "cornsilk4 8b8878 crimson dc143c cyan 00ffff cyan1 00ffff cyan2 00eeee cyan3 00cdcd cyan4 "
    "008b8b darkblue 00008b darkcyan 008b8b darkgoldenrod b8860b darkgoldenrod1 ffb90f "
    "darkgoldenrod2 eead0e darkgoldenrod3 cd950c darkgoldenrod4 8b6508 darkgray a9a9a9 darkgreen "
    "006400 darkgrey a9a9a9 darkkhaki bdb76b darkmagenta 8b008b darkolivegreen 556b2f "
    "darkolivegreen1 caff70 darkolivegreen2 bcee68 darkolivegreen3 a2cd5a darkolivegreen4 6e8b3d "
    "darkorange ff8c00 darkorange1 ff7f00 darkorange2 ee7600 darkorange3 cd6600 darkorange4 "
    "8b4500 darkorchid 9932cc darkorchid1 bf3eff darkorchid2 b23aee darkorchid3 9a32cd "
    "darkorchid4 68228b darkred 8b0000 darksalmon e9967a darkseagreen 8fbc8f darkseagreen1 c1ffc1 "
    "darkseagreen2 b4eeb4 darkseagreen3 9bcd9b darkseagreen4 698b69 darkslateblue 483d8b "
    "darkslategray 2f4f4f darkslategray1 97ffff darkslategray2 8deeee darkslategray3 79cdcd "
    "darkslategray4 528b8b darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3 deeppink "
    "ff1493 deeppink1 ff1493 deeppink2 ee1289 deeppink3 cd1076 deeppink4 8b0a50 deepskyblue "
    "00bfff deepskyblue1 00bfff deepskyblue2 00b2ee deepskyblue3 009acd deepskyblue4 00688b "
    "dimgray 696969 dimgrey 696969 dodgerblue 1e90ff dodgerblue1 1e90ff dodgerblue2 1c86ee "
    "dodgerblue3 1874cd dodgerblue4 104e8b firebrick b22222 firebrick1 ff3030 firebrick2 ee2c2c "
    "firebrick3 cd2626 firebrick4 8b1a1a floralwhite fffaf0 forestgreen 228b22 fractal 808080 "
    "freeze 000000 fuchsia ff00ff gainsboro dcdcdc ghostwhite f8f8ff gold ffd700 gold1 ffd700 "
    "gold2 eec900 gold3 cdad00 gold4 8b7500 goldenrod daa520 goldenrod1 ffc125 goldenrod2 eeb422 "
    "goldenrod3 cd9b1d goldenrod4 8b6914 gray 7e7e7e gray0 000000 gray1 030303 gray10 1a1a1a "
    "gray100 ffffff gray11 1c1c1c gray12 1f1f1f gray13 212121 gray14 242424 gray15 262626 gray16 "
    "292929 gray17 2b2b2b gray18 2e2e2e gray19 303030 gray2 050505 gray20 333333 gray21 363636 "
    "gray22 383838 gray23 3b3b3b gray24 3d3d3d gray25 404040 gray26 424242 gray27 454545 gray28 "
    "474747 gray29 4a4a4a gray3 080808 gray30 4d4d4d gray31 4f4f4f gray32 525252 gray33 545454 "
    "gray34 575757 gray35 595959 gray36 5c5c5c gray37 5e5e5e gray38 616161 gray39 636363 gray4 "
    "0a0a0a gray40 666666 gray41 696969 gray42 6b6b6b gray43 6e6e6e gray44 707070 gray45 737373 "
    "gray46 757575 gray47 787878 gray48 7a7a7a gray49 7d7d7d gray5 0d0d0d gray50 7f7f7f gray51 "
    "828282 gray52 858585 gray53 878787 gray54 8a8a8a gray55 8c8c8c gray56 8f8f8f gray57 919191 "
    "gray58 949494 gray59 969696 gray6 0f0f0f gray60 999999 gray61 9c9c9c gray62 9e9e9e gray63 "
    "a1a1a1 gray64 a3a3a3 gray65 a6a6a6 gray66 a8a8a8 gray67 ababab gray68 adadad gray69 b0b0b0 "
    "gray7 121212 gray70 b3b3b3 gray71 b5b5b5 gray72 b8b8b8 gray73 bababa gray74 bdbdbd gray75 "
    "bfbfbf gray76 c2c2c2 gray77 c4c4c4 gray78 c7c7c7 gray79 c9c9c9 gray8 141414 gray80 cccccc "
    "gray81 cfcfcf gray82 d1d1d1 gray83 d4d4d4 gray84 d6d6d6 gray85 d9d9d9 gray86 dbdbdb gray87 "
    "dedede gray88 e0e0e0 gray89 e3e3e3 gray9 171717 gray90 e5e5e5 gray91 e8e8e8 gray92 ebebeb "
    "gray93 ededed gray94 f0f0f0 gray95 f2f2f2 gray96 f5f5f5 gray97 f7f7f7 gray98 fafafa gray99 "
    "fcfcfc green 008000 green1 00ff00 green2 00ee00 green3 00cd00 green4 008b00 greenyellow "
    "adff2f grey bebebe grey0 000000 grey1 030303 grey10 1a1a1a grey100 ffffff grey11 1c1c1c "
    "grey12 1f1f1f grey13 212121 grey14 242424 grey15 262626 grey16 292929 grey17 2b2b2b grey18 "
    "2e2e2e grey19 303030 grey2 050505 grey20 333333 grey21 363636 grey22 383838 grey23 3b3b3b "
    "grey24 3d3d3d grey25 404040 grey26 424242 grey27 454545 grey28 474747 grey29 4a4a4a grey3 "
    "080808 grey30 4d4d4d grey31 4f4f4f grey32 525252 grey33 545454 grey34 575757 grey35 595959 "
    "grey36 5c5c5c grey37 5e5e5e grey38 616161 grey39 636363 grey4 0a0a0a grey40 666666 grey41 "
    "696969 grey42 6b6b6b grey43 6e6e6e grey44 707070 grey45 737373 grey46 757575 grey47 787878 "
    "grey48 7a7a7a grey49 7d7d7d grey5 0d0d0d grey50 7f7f7f grey51 828282 grey52 858585 grey53 "
    "878787 grey54 8a8a8a grey55 8c8c8c grey56 8f8f8f grey57 919191 grey58 949494 grey59 969696 "
    "grey6 0f0f0f grey60 999999 grey61 9c9c9c grey62 9e9e9e grey63 a1a1a1 grey64 a3a3a3 grey65 "
    "a6a6a6 grey66 a8a8a8 grey67 ababab grey68 adadad grey69 b0b0b0 grey7 121212 grey70 b3b3b3 "
    "grey71 b5b5b5 grey72 b8b8b8 grey73 bababa grey74 bdbdbd grey75 bfbfbf grey76 c2c2c2 grey77 "
    "c4c4c4 grey78 c7c7c7 grey79 c9c9c9 grey8 141414 grey80 cccccc grey81 cfcfcf grey82 d1d1d1 "
    "grey83 d4d4d4 grey84 d6d6d6 grey85 d9d9d9 grey86 dbdbdb grey87 dedede grey88 e0e0e0 grey89 "
    "e3e3e3 grey9 171717 grey90 e5e5e5 grey91 e8e8e8 grey92 ebebeb grey93 ededed grey94 f0f0f0 "
    "grey95 f2f2f2 grey96 f5f5f5 grey97 f7f7f7 grey98 fafafa grey99 fcfcfc honeydew f0fff0 "
    "honeydew1 f0fff0 honeydew2 e0eee0 honeydew3 c1cdc1 honeydew4 838b83 hotpink ff69b4 hotpink1 "
    "ff6eb4 hotpink2 ee6aa7 hotpink3 cd6090 hotpink4 8b3a62 indianred cd5c5c indianred1 ff6a6a "
    "indianred2 ee6363 indianred3 cd5555 indianred4 8b3a3a indigo 4b0082 ivory fffff0 ivory1 "
    "fffff0 ivory2 eeeee0 ivory3 cdcdc1 ivory4 8b8b83 khaki f0e68c khaki1 fff68f khaki2 eee685 "
    "khaki3 cdc673 khaki4 8b864e lavender e6e6fa lavenderblush fff0f5 lavenderblush1 fff0f5 "
    "lavenderblush2 eee0e5 lavenderblush3 cdc1c5 lavenderblush4 8b8386 lawngreen 7cfc00 "
    "lemonchiffon fffacd lemonchiffon1 fffacd lemonchiffon2 eee9bf lemonchiffon3 cdc9a5 "
    "lemonchiffon4 8b8970 lightblue add8e6 lightblue1 bfefff lightblue2 b2dfee lightblue3 9ac0cd "
    "lightblue4 68838b lightcoral f08080 lightcyan e0ffff lightcyan1 e0ffff lightcyan2 d1eeee "
    "lightcyan3 b4cdcd lightcyan4 7a8b8b lightgoldenrod eedd82 lightgoldenrod1 ffec8b "
    "lightgoldenrod2 eedc82 lightgoldenrod3 cdbe70 lightgoldenrod4 8b814c lightgoldenrodyellow "
    "fafad2 lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1 lightpink1 "
    "ffaeb9 lightpink2 eea2ad lightpink3 cd8c95 lightpink4 8b5f65 lightsalmon ffa07a lightsalmon1 "
    "ffa07a lightsalmon2 ee9572 lightsalmon3 cd8162 lightsalmon4 8b5742 lightseagreen 20b2aa "
    "lightskyblue 87cefa lightskyblue1 b0e2ff lightskyblue2 a4d3ee lightskyblue3 8db6cd "
    "lightskyblue4 607b8b lightslateblue 8470ff lightslategray 778899 lightslategrey 778899 "
    "lightsteelblue b0c4de lightsteelblue1 cae1ff lightsteelblue2 bcd2ee lightsteelblue3 a2b5cd "
    "lightsteelblue4 6e7b8b lightyellow ffffe0 lightyellow1 ffffe0 lightyellow2 eeeed1 "
    "lightyellow3 cdcdb4 lightyellow4 8b8b7a lime 00ff00 limegreen 32cd32 linen faf0e6 magenta "
    "ff00ff magenta1 ff00ff magenta2 ee00ee magenta3 cd00cd magenta4 8b008b maroon 800000 maroon1 "
    "ff34b3 maroon2 ee30a7 maroon3 cd2990 maroon4 8b1c62 matte 000000 mediumaquamarine 66cdaa "
    "mediumblue 0000cd mediumforestgreen 32814b mediumgoldenrod d1c166 mediumorchid ba55d3 "
    "mediumorchid1 e066ff mediumorchid2 d15fee mediumorchid3 b452cd mediumorchid4 7a378b "
    "mediumpurple 9370db mediumpurple1 ab82ff mediumpurple2 9f79ee mediumpurple3 8968cd "
    "mediumpurple4 5d478b mediumseagreen 3cb371 mediumslateblue 7b68ee mediumspringgreen 00fa9a "
    "mediumturquoise 48d1cc mediumvioletred c71585 midnightblue 191970 mintcream f5fffa mistyrose "
    "ffe4e1 mistyrose1 ffe4e1 mistyrose2 eed5d2 mistyrose3 cdb7b5 mistyrose4 8b7d7b moccasin "
    "ffe4b5 navajowhite ffdead navajowhite1 ffdead navajowhite2 eecfa1 navajowhite3 cdb38b "
    "navajowhite4 8b795e navy 000080 navyblue 000080 oldlace fdf5e6 olive 808000 olivedrab 6b8e23 "
    "olivedrab1 c0ff3e olivedrab2 b3ee3a olivedrab3 9acd32 olivedrab4 698b22 opaque 000000 orange "
    "ffa500 orange1 ffa500 orange2 ee9a00 orange3 cd8500 orange4 8b5a00 orangered ff4500 "
    "orangered1 ff4500 orangered2 ee4000 orangered3 cd3700 orangered4 8b2500 orchid da70d6 "
    "orchid1 ff83fa orchid2 ee7ae9 orchid3 cd69c9 orchid4 8b4789 palegoldenrod eee8aa palegreen "
    "98fb98 palegreen1 9aff9a palegreen2 90ee90 palegreen3 7ccd7c palegreen4 548b54 paleturquoise "
    "afeeee paleturquoise1 bbffff paleturquoise2 aeeeee paleturquoise3 96cdcd paleturquoise4 "
    "668b8b palevioletred db7093 palevioletred1 ff82ab palevioletred2 ee799f palevioletred3 "
    "cd6889 palevioletred4 8b475d papayawhip ffefd5 peachpuff ffdab9 peachpuff1 ffdab9 peachpuff2 "
    "eecbad peachpuff3 cdaf95 peachpuff4 8b7765 peru cd853f pink ffc0cb pink1 ffb5c5 pink2 eea9b8 "
    "pink3 cd919e pink4 8b636c plum dda0dd plum1 ffbbff plum2 eeaeee plum3 cd96cd plum4 8b668b "
    "powderblue b0e0e6 purple 800080 purple1 9b30ff purple2 912cee purple3 7d26cd purple4 551a8b "
    "red ff0000 red1 ff0000 red2 ee0000 red3 cd0000 red4 8b0000 rosybrown bc8f8f rosybrown1 "
    "ffc1c1 rosybrown2 eeb4b4 rosybrown3 cd9b9b rosybrown4 8b6969 royalblue 4169e1 royalblue1 "
    "4876ff royalblue2 436eee royalblue3 3a5fcd royalblue4 27408b saddlebrown 8b4513 salmon "
    "fa8072 salmon1 ff8c69 salmon2 ee8262 salmon3 cd7054 salmon4 8b4c39 sandybrown f4a460 "
    "seagreen 2e8b57 seagreen1 54ff9f seagreen2 4eee94 seagreen3 43cd80 seagreen4 2e8b57 seashell "
    "fff5ee seashell1 fff5ee seashell2 eee5de seashell3 cdc5bf seashell4 8b8682 sienna a0522d "
    "sienna1 ff8247 sienna2 ee7942 sienna3 cd6839 sienna4 8b4726 silver c0c0c0 skyblue 87ceeb "
    "skyblue1 87ceff skyblue2 7ec0ee skyblue3 6ca6cd skyblue4 4a708b slateblue 6a5acd slateblue1 "
    "836fff slateblue2 7a67ee slateblue3 6959cd slateblue4 473c8b slategray 708090 slategray1 "
    "c6e2ff slategray2 b9d3ee slategray3 9fb6cd slategray4 6c7b8b slategrey 708090 snow fffafa "
    "snow1 fffafa snow2 eee9e9 snow3 cdc9c9 snow4 8b8989 springgreen 00ff7f springgreen1 00ff7f "
    "springgreen2 00ee76 springgreen3 00cd66 springgreen4 008b45 steelblue 4682b4 steelblue1 "
    "63b8ff steelblue2 5cacee steelblue3 4f94cd steelblue4 36648b tan d2b48c tan1 ffa54f tan2 "
    "ee9a49 tan3 cd853f tan4 8b5a2b teal 008080 thistle d8bfd8 thistle1 ffe1ff thistle2 eed2ee "
    "thistle3 cdb5cd thistle4 8b7b8b tomato ff6347 tomato1 ff6347 tomato2 ee5c42 tomato3 cd4f39 "
    "tomato4 8b3626 turquoise 40e0d0 turquoise1 00f5ff turquoise2 00e5ee turquoise3 00c5cd "
    "turquoise4 00868b violet ee82ee violetred d02090 violetred1 ff3e96 violetred2 ee3a8c "
    "violetred3 cd3278 violetred4 8b2252 wheat f5deb3 wheat1 ffe7ba wheat2 eed8ae wheat3 cdba96 "
    "wheat4 8b7e66 white ffffff whitesmoke f5f5f5 yellow ffff00 yellow1 ffff00 yellow2 eeee00 "
    "yellow3 cdcd00 yellow4 8b8b00 yellowgreen 9acd32 "
)
ЦВЕТА = {}
for _и, _з in zip(*[iter(_ИМЕНА_ЦВЕТОВ.split())] * 2):
    ЦВЕТА[_и] = (int(_з[:2], 16), int(_з[2:4], 16), int(_з[4:], 16))
del _и, _з

# Обратное имя цвета в txt: — какое имя выбирает IM 6.9 (снято с настоящего
# `convert ... txt:-` по всем цветам таблицы); прочие цвета IM пишет как srgb(r,g,b).
_ОБРАТНЫЕ = (
    "f0f8ff AliceBlue faebd7 AntiqueWhite 00ffff cyan 7fffd4 aquamarine 66cdaa MediumAquamarine "
    "f0ffff azure f5f5dc beige ffe4c4 bisque 000000 black ffebcd BlanchedAlmond 0000ff blue "
    "0000cd MediumBlue 00008b DarkBlue 8a2be2 BlueViolet a52a2a brown deb887 burlywood 5f9ea0 "
    "CadetBlue 7fff00 chartreuse d2691e chocolate 8b4513 SaddleBrown ff7f50 coral 6495ed "
    "CornflowerBlue fff8dc cornsilk dc143c crimson 008b8b DarkCyan b8860b DarkGoldenrod a9a9a9 "
    "DarkGray 006400 DarkGreen bdb76b DarkKhaki 8b008b DarkMagenta 556b2f DarkOliveGreen ff8c00 "
    "DarkOrange 9932cc DarkOrchid 8b0000 DarkRed e9967a DarkSalmon 8fbc8f DarkSeaGreen 483d8b "
    "DarkSlateBlue 2f4f4f DarkSlateGray 00ced1 DarkTurquoise 9400d3 DarkViolet ff1493 DeepPink "
    "00bfff DeepSkyBlue 696969 DimGray 1e90ff DodgerBlue b22222 firebrick fffaf0 FloralWhite "
    "228b22 ForestGreen 808080 fractal ff00ff magenta dcdcdc gainsboro f8f8ff GhostWhite ffd700 "
    "gold daa520 goldenrod 7e7e7e gray 030303 grey1 1a1a1a grey10 ffffff white 1c1c1c grey11 "
    "1f1f1f grey12 212121 grey13 242424 grey14 262626 grey15 292929 grey16 2b2b2b grey17 2e2e2e "
    "grey18 303030 grey19 050505 grey2 333333 grey20 363636 grey21 383838 grey22 3b3b3b grey23 "
    "3d3d3d grey24 404040 grey25 424242 grey26 454545 grey27 474747 grey28 4a4a4a grey29 080808 "
    "grey3 4d4d4d grey30 4f4f4f grey31 525252 grey32 545454 grey33 575757 grey34 595959 grey35 "
    "5c5c5c grey36 5e5e5e grey37 616161 grey38 636363 grey39 0a0a0a grey4 666666 grey40 6b6b6b "
    "grey42 6e6e6e grey43 707070 grey44 737373 grey45 757575 grey46 787878 grey47 7a7a7a grey48 "
    "7d7d7d grey49 0d0d0d grey5 7f7f7f grey50 828282 grey51 858585 grey52 878787 grey53 8a8a8a "
    "grey54 8c8c8c grey55 8f8f8f grey56 919191 grey57 949494 grey58 969696 grey59 0f0f0f grey6 "
    "999999 grey60 9c9c9c grey61 9e9e9e grey62 a1a1a1 grey63 a3a3a3 grey64 a6a6a6 grey65 a8a8a8 "
    "grey66 ababab grey67 adadad grey68 b0b0b0 grey69 121212 grey7 b3b3b3 grey70 b5b5b5 grey71 "
    "b8b8b8 grey72 bababa grey73 bdbdbd grey74 bfbfbf grey75 c2c2c2 grey76 c4c4c4 grey77 c7c7c7 "
    "grey78 c9c9c9 grey79 141414 grey8 cccccc grey80 cfcfcf grey81 d1d1d1 grey82 d4d4d4 grey83 "
    "d6d6d6 grey84 d9d9d9 grey85 dbdbdb grey86 dedede grey87 e0e0e0 grey88 e3e3e3 grey89 171717 "
    "grey9 e5e5e5 grey90 e8e8e8 grey91 ebebeb grey92 ededed grey93 f0f0f0 grey94 f2f2f2 grey95 "
    "f5f5f5 grey96 f7f7f7 grey97 fafafa grey98 fcfcfc grey99 008000 green 00ff00 lime bebebe grey "
    "f0fff0 honeydew ff69b4 HotPink cd5c5c IndianRed 4b0082 indigo fffff0 ivory f0e68c khaki "
    "e6e6fa lavender fff0f5 LavenderBlush 7cfc00 LawnGreen fffacd LemonChiffon add8e6 LightBlue "
    "f08080 LightCoral e0ffff LightCyan fafad2 LightGoldenrodYellow d3d3d3 LightGray 90ee90 "
    "LightGreen ffb6c1 LightPink ffa07a LightSalmon 20b2aa LightSeaGreen 87cefa LightSkyBlue "
    "778899 LightSlateGray b0c4de LightSteelBlue ffffe0 LightYellow 32cd32 LimeGreen faf0e6 linen "
    "800000 maroon ba55d3 MediumOrchid 9370db MediumPurple 3cb371 MediumSeaGreen 7b68ee "
    "MediumSlateBlue 00fa9a MediumSpringGreen 48d1cc MediumTurquoise c71585 MediumVioletRed "
    "191970 MidnightBlue f5fffa MintCream ffe4e1 MistyRose ffe4b5 moccasin ffdead NavajoWhite "
    "000080 navy fdf5e6 OldLace 808000 olive 6b8e23 OliveDrab 9acd32 YellowGreen ffa500 orange "
    "ff4500 OrangeRed da70d6 orchid eee8aa PaleGoldenrod 98fb98 PaleGreen afeeee PaleTurquoise "
    "db7093 PaleVioletRed ffefd5 PapayaWhip ffdab9 PeachPuff cd853f peru ffc0cb pink dda0dd plum "
    "b0e0e6 PowderBlue 800080 purple ff0000 red bc8f8f RosyBrown 4169e1 RoyalBlue fa8072 salmon "
    "f4a460 SandyBrown 2e8b57 SeaGreen fff5ee seashell a0522d sienna c0c0c0 silver 87ceeb SkyBlue "
    "6a5acd SlateBlue 708090 SlateGray fffafa snow 00ff7f SpringGreen 4682b4 SteelBlue d2b48c tan "
    "008080 teal d8bfd8 thistle ff6347 tomato 40e0d0 turquoise ee82ee violet f5deb3 wheat ffff00 "
    "yellow "
)
ИМЯ_ПО_ЦВЕТУ = dict(zip(*[iter(_ОБРАТНЫЕ.split())] * 2))


def _цвет(текст, прог="convert"):
    """Цвет ImageMagick → (r, g, b, a). Имя, #rgb, #rrggbb(aa), rgb(), rgba(), grayNN."""
    т = текст.strip().lower().replace(" ", "")
    if т in ("none", "transparent", "freeze", "matte"):
        return (0, 0, 0, 0)
    if т in ЦВЕТА:
        return ЦВЕТА[т] + (255,)
    м = re.fullmatch(r"gr[ae]y(\d{1,3})", т)
    if м and int(м.group(1)) <= 100:
        у = round(int(м.group(1)) * 255 / 100)
        return (у, у, у, 255)
    if т.startswith("#"):
        ш = т[1:]
        try:
            if len(ш) in (3, 4):
                ч = [int(с * 2, 16) for с in ш]
            elif len(ш) in (6, 8):
                ч = [int(ш[i:i + 2], 16) for i in range(0, len(ш), 2)]
            elif len(ш) == 12:
                ч = [int(ш[i:i + 4], 16) >> 8 for i in range(0, 12, 4)]
            else:
                ч = None
        except ValueError:
            ч = None
        if ч:
            return tuple(ч[:3]) + ((ч[3],) if len(ч) == 4 else (255,))
    м = re.fullmatch(r"(rgba?|srgba?)\(([^)]*)\)", т)
    if м:
        части = м.group(2).split(",")
        try:
            знач = []
            for i, ч in enumerate(части[:3]):
                знач.append(round(float(ч[:-1]) * 2.55) if ч.endswith("%") else int(float(ч)))
            альфа = 255
            if len(части) > 3:
                а = части[3]
                альфа = round(float(а[:-1]) * 2.55) if а.endswith("%") else round(float(а) * 255)
            return tuple(max(0, min(255, в)) for в in знач) + (max(0, min(255, альфа)),)
        except ValueError:
            pass
    raise Отказ(_ошибка(прог, "unrecognized color", текст, ГДЕ["color"]))


# ═════════════════════════ геометрия ═════════════════════════

_ГЕОМЕТРИЯ = re.compile(
    r"^(?P<w>\d+(?:\.\d+)?)?(?:x(?P<h>\d+(?:\.\d+)?)?)?(?P<pct>%)?"
    r"(?P<flag>[!<>^@]*)(?P<x>[+-]\d+(?:\.\d+)?)?(?P<y>[+-]\d+(?:\.\d+)?)?(?P<flag2>[!<>^@%]*)$")


def _геометрия(текст, прог="convert"):
    """`800x600^+10+20` → словарь: w, h (или None), pct, флаги, x, y."""
    м = _ГЕОМЕТРИЯ.match(текст.strip())
    if not м or not текст.strip():
        raise Отказ(_ошибка(прог, "invalid argument for option", текст, ГДЕ["geometry"]))
    флаги = (м.group("flag") or "") + (м.group("flag2") or "")
    return {"w": float(м.group("w")) if м.group("w") else None,
            "h": float(м.group("h")) if м.group("h") else None,
            "pct": bool(м.group("pct")) or "%" in флаги, "flags": флаги,
            "x": float(м.group("x")) if м.group("x") else 0.0,
            "y": float(м.group("y")) if м.group("y") else 0.0,
            "has_xy": м.group("x") is not None}


def _размер_по_геометрии(ш, в, г):
    """Итоговый размер для -resize по правилам ImageMagick (%, !, >, <, ^, @)."""
    if г["pct"]:
        пш = г["w"] if г["w"] is not None else 100.0
        пв = г["h"] if г["h"] is not None else пш
        return max(1, int(ш * пш / 100.0 + 0.5)), max(1, int(в * пв / 100.0 + 0.5))
    if "@" in г["flags"]:
        площадь = г["w"] or ш * в
        k = (площадь / (ш * в)) ** 0.5
        return max(1, int(ш * k)), max(1, int(в * k))
    цш, цв = г["w"], г["h"]
    if "!" in г["flags"] and цш and цв:
        новый = (int(цш), int(цв))
    else:
        if цш is None and цв is None:
            return ш, в
        кш = цш / ш if цш else None
        кв = цв / в if цв else None
        if кш is None:
            k = кв
        elif кв is None:
            k = кш
        elif "^" in г["flags"]:
            k = max(кш, кв)
        else:
            k = min(кш, кв)
        новый = (max(1, int(ш * k + 0.5)), max(1, int(в * k + 0.5)))
    if ">" in г["flags"] and новый[0] >= ш and новый[1] >= в:
        return ш, в
    if "<" in г["flags"] and новый[0] <= ш and новый[1] <= в:
        return ш, в
    return новый


ТЯГОТЕНИЕ = {"northwest": (0, 0), "north": (1, 0), "northeast": (2, 0), "west": (0, 1),
             "center": (1, 1), "east": (2, 1), "southwest": (0, 2), "south": (1, 2),
             "southeast": (2, 2), "none": (0, 0), "forget": (0, 0)}


def _место(гравитация, ш, в, вш, вв, x=0, y=0):
    """Левый верхний угол вставки вш×вв в ш×в по тяготению и смещению, как у ImageMagick."""
    гх, гу = ТЯГОТЕНИЕ.get((гравитация or "northwest").lower(), (0, 0))
    left = [x, (ш - вш) // 2 + x, ш - вш - x][гх]
    top = [y, (в - вв) // 2 + y, в - вв - y][гу]
    return int(left), int(top)


# ═════════════════════════ сторона хозяина ═════════════════════════

class _Файлы:
    """Тонкая сторона хозяина. Только обращение наружу; пути — как написал агент."""

    @host("read")
    async def читать(self, access, пути):
        итог = []
        for запрос in пути:
            путь, размер = (запрос["path"], запрос["size"]) if isinstance(запрос, dict) else (запрос, None)
            try:
                св = access.info(путь)
                if св is None:
                    итог.append({"error": "missing"})
                elif св.get("directory"):
                    итог.append({"error": "directory"})
                elif размер is not None and св["size"] != размер:
                    итог.append({"error": "size changed"})
                else:
                    данные = access.read(путь, size=размер + 1) if размер is not None else access.read(путь)
                    итог.append({"bytes": данные} if размер is None or len(данные) == размер
                                else {"error": "size changed"})
            except FileNotFoundError:
                итог.append({"error": "missing"})
            except PermissionError:
                итог.append({"error": "denied"})
        return итог

    @host("info")
    async def сведения(self, access, пути):
        итог = []
        for путь in пути:
            try:
                итог.append(access.info(путь))
            except (FileNotFoundError, PermissionError):
                итог.append(None)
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
                итог.append("Is a directory" if isinstance(e, IsADirectoryError) else "Not a directory")
        return итог


# ═════════════════════════ чтение и запись картинок ═════════════════════════

ЧИТАЕМЫЕ = {"png", "apng", "jpeg", "gif", "bmp", "dib", "tiff", "tga", "qoi", "pnm", "pcx",
            "ico", "cur", "xbm", "xpm", "svg", "emf", "wmf"}
ПИШЕМЫЕ = {"PNG": "png", "JPEG": "jpeg", "JPG": "jpeg", "GIF": "gif", "APNG": "png"}
ИМЯ_ФОРМАТА = {"png": "PNG", "apng": "PNG", "jpeg": "JPEG", "gif": "GIF", "bmp": "BMP",
               "dib": "BMP", "tiff": "TIFF", "tga": "TGA", "qoi": "QOI", "pnm": "PNM",
               "pcx": "PCX", "ico": "ICO", "cur": "CUR", "xbm": "XBM", "xpm": "XPM",
               "svg": "SVG", "emf": "EMF", "wmf": "WMF"}
РАСШИРЕНИЕ_В_ФОРМАТ = {"jpg": "JPEG", "jpeg": "JPEG", "jpe": "JPEG", "png": "PNG",
                       "gif": "GIF", "apng": "APNG", "webp": "WEBP", "bmp": "BMP",
                       "tif": "TIFF", "tiff": "TIFF", "pdf": "PDF", "ico": "ICO",
                       "tga": "TGA", "ppm": "PPM", "pgm": "PGM", "pbm": "PBM",
                       "svg": "SVG", "heic": "HEIC", "avif": "AVIF", "eps": "EPS",
                       "ps": "PS", "jxl": "JXL", "qoi": "QOI", "xpm": "XPM", "pcx": "PCX",
                       "txt": "TXT", "jp2": "JP2"}
ЗАПРЕЩЕНО_ПОЛИТИКОЙ = {"PDF", "PS", "EPS", "XPS"}


def _формат_имени(имя):
    """`png:out` / `out.png` / `-` → (ФОРМАТ или None, имя файла)."""
    м = re.match(r"^([A-Za-z0-9]{2,5}):(.*)$", имя)
    if м and м.group(1).upper() in set(РАСШИРЕНИЕ_В_ФОРМАТ.values()) | {"JPG", "XC", "TXT", "INFO"}:
        ф = м.group(1).upper()
        return ("JPEG" if ф == "JPG" else ф), м.group(2)
    расш = posixpath.splitext(имя)[1][1:].lower()
    return РАСШИРЕНИЕ_В_ФОРМАТ.get(расш, расш.upper() or None), имя


# Форматы без сигнатуры: IM узнаёт их только по расширению имени.
ТОЛЬКО_ПО_ИМЕНИ = {"tga": ("tga", "icb", "vda", "vst")}


def _сигнатура(данные, имя=None):
    mi = _mi()
    try:
        вид = mi.sniff(данные)
    except Exception:
        return None
    if вид in ТОЛЬКО_ПО_ИМЕНИ and (имя is None or posixpath.splitext(имя)[1][1:].lower()
                                     not in ТОЛЬКО_ПО_ИМЕНИ[вид]):
        return None
    return вид


def декодировать(прог, имя, данные, кадры=None, размер_jpeg=None, плотность=None):
    """Байты файла → список кадров microimg (каждый кадр анимации — своя картинка, как у IM)."""
    mi = _mi()
    вид = _сигнатура(данные, имя)
    if вид is None and (данные.lstrip()[:5] in (b"<?xml", b"<svg ") or b"<svg" in данные[:1024]):
        вид = "svg"
    if вид is None and данные[:4] == b"%PDF":
        raise Отказ(_ошибка(прог, "attempt to perform an operation not allowed by the security policy",
                            "PDF", ГДЕ["policy"]))
    if вид is None:
        расш = posixpath.splitext(имя)[1][1:].lower()
        if расш in ("txt", "text"):
            raise Отказ(_ошибка(прог, "improper image header", имя, ГДЕ["header"]))
        raise Отказ(_ошибка(прог, "no decode delegate for this image format",
                            расш.upper(), ГДЕ["decode"]))
    try:
        if вид == "svg":
            текст = данные.decode("utf-8", "replace")
            холст = mi.render_svg(текст, multiplier=1.0)
            итог = [(холст.to_frame(), "svg")]
        elif вид in ("emf", "wmf"):
            холст = mi.render_svg(mi.metafile_to_svg(данные))
            итог = [(холст.to_frame(), вид)]
        else:
            масштаб = 1
            if размер_jpeg and вид == "jpeg":
                масштаб = _масштаб_jpeg(mi, данные, размер_jpeg)
            анимация = mi.decode(данные, scale=масштаб) if масштаб > 1 else mi.decode(данные)
            итог = [(к, вид) for к in анимация.frames]
            if вид in ("png", "apng"):
                # IM 6 читает у APNG только картинку по умолчанию — как обычный PNG.
                итог = итог[:1]
            for i, (к, в) in enumerate(итог):
                if анимация.is_animated:
                    итог[i] = (к, в)
    except Отказ:
        raise
    except Exception as e:
        if isinstance(e, getattr(mi, "LimitExceededError", ())):
            raise Отказ(_ошибка(прог, "cache resources exhausted", имя,
                                ГДЕ["area"]))
        raise Отказ(_ошибка(прог, "improper image header", имя, ГДЕ["header"]))
    if кадры is not None:
        отобрано = [итог[i] for i in кадры if 0 <= i < len(итог)]
        if not отобрано:
            raise Отказ(_ошибка(прог, "no images defined", имя, ГДЕ["noimages"]))
        итог = отобрано
    return итог


def _масштаб_jpeg(mi, данные, размер):
    """`-define jpeg:size=WxH` и большой JPEG: наибольшее 1/2, 1/4, 1/8, не мельче нужного."""
    try:
        мета = mi.probe(данные)
        ш, в = мета.frame_metas[0].width, мета.frame_metas[0].height
    except Exception:
        return 1
    нш, нв = размер
    лучший = 1
    for s in (2, 4, 8):
        if ш // s >= нш and в // s >= нв:
            лучший = s
    return лучший


def кодировать(прог, формат, кадры, качество=None, задержка=None, повтор=0):
    """Кадры → байты файла. Пишутся PNG, JPEG, GIF; иное — штатный текст про delegate."""
    mi = _mi()
    if формат in ЗАПРЕЩЕНО_ПОЛИТИКОЙ:
        raise Отказ(_ошибка(прог, "attempt to perform an operation not allowed by the security policy",
                            формат, ГДЕ["policy"]))
    вид = ПИШЕМЫЕ.get(формат)
    if вид is None:
        raise Отказ(_ошибка(прог, "no encode delegate for this image format", формат, ГДЕ["encode"]))
    if вид == "jpeg":
        кадр = кадры[0]
        if mi.has_alpha(кадр.pixel_format) if hasattr(mi, "has_alpha") else кадр.pixel_format.endswith("a8"):
            кадр = _на_фон(кадр, (255, 255, 255, 255))
        return bytes(mi.encode_jpeg(кадр, quality=int(качество or 92)))
    if len(кадры) > 1:
        длит = [к.duration_ms if (к.duration_ms or 0) > 0 else 100 for к in кадры]
        if задержка is not None:
            длит = [задержка * 10] * len(кадры)
        готовые = [mi.make_frame(к.width, к.height, к.pixel_format, к.data, duration_ms=д)
                   for к, д in zip(кадры, длит)]
        анимация = mi.build_animation(готовые, loop_count=повтор or 0)
        return bytes(mi.encode_gif(анимация) if вид == "gif" else mi.encode_png(анимация))
    кадр = кадры[0]
    if вид == "gif":
        return bytes(mi.encode_gif(кадр))
    уровень = 6
    if качество is not None:
        уровень = max(0, min(9, int(качество) // 10))
    return bytes(mi.encode_png(кадр, level=уровень))


def _на_фон(кадр, цвет):
    """Альфа → подложка цветом (для JPEG и -flatten)."""
    mi = _mi()
    холст = mi.Canvas(кадр.width, кадр.height, "bgr8" if цвет[3] == 255 else "bgra8")
    g = холст.graphics()
    g.fill(цвет)
    g.alpha_blit(mi.Canvas.from_frame(_в_bgra(кадр)), 0, 0)
    return холст.to_frame()


def _в_bgra(кадр):
    mi = _mi()
    return кадр if кадр.pixel_format == "bgra8" else mi.convert(кадр, "bgra8")


# ═════════════════════════ язык ImageMagick: объявление ═════════════════════════
#
# Имя → (параметр, берёт значение, описание). Из этой таблицы строятся флаги движка, а
# интерпретатор берёт порядок из ctx.written. Чего здесь нет — того в оболочке нет.

ОПЦИИ = {
    # настройки
    "-size": ("size", True, "Width and height of new images: -size 100x50"),
    "-fill": ("fill", True, "Colour to fill shapes and text with"),
    "-stroke": ("stroke", True, "Colour of outlines"),
    "-strokewidth": ("strokewidth", True, "Width of outlines"),
    "-pointsize": ("pointsize", True, "Font size for text"),
    "-font": ("font", True, "Font: a family name or a .ttf/.otf file"),
    "-gravity": ("gravity", True, "Placement: north, south, east, west, center, southeast..."),
    "-background": ("background", True, "Background colour"),
    "-bordercolor": ("bordercolor", True, "Border colour"),
    "-quality": ("quality", True, "JPEG quality 1-100 / PNG compression"),
    "-write": ("write", True, "Write the images so far to a file and carry on: -write big.jpg"),
    "-filter": ("filter", True, "Resize filter: Point, Box, Triangle"),
    "-delay": ("delay", True, "Animation delay in 1/100 s"),
    "-loop": ("loop", True, "Animation repeat count, 0 = forever"),
    "-density": ("density", True, "Resolution for vector input"),
    "-define": ("define", True, "Coder option, e.g. jpeg:size=WxH"),
    "-fuzz": ("fuzz", True, "Colour tolerance, e.g. 5%"),
    "-compose": ("compose", True, "Composite operator: Over, Multiply, Difference, Plus, Minus"),
    "-channel": ("channel", True, "Channels to work on: R, G, B, A"),
    "-geometry": ("geometry", True, "Size and position for -composite"),
    "-limit": ("limit", True, "Resource limit: -limit memory 256MiB"),
    "-dispose": ("dispose", True, "GIF disposal method"),
    "-type": ("type", True, "Image type: Grayscale, TrueColor"),
    "-depth": ("depth", True, "Bits per channel"),
    "-alpha": ("alpha", True, "Alpha channel: off, on, set, remove, opaque"),
    "-colorspace": ("colorspace", True, "Colorspace: Gray, sRGB"),
    "-units": ("units", True, "Resolution units"),
    "-interlace": ("interlace", True, "Interlacing: None, Plane, Line"),
    "-sampling-factor": ("sampling", True, "JPEG chroma subsampling, e.g. 4:2:0"),
    # операторы со значением
    "-resize": ("resize", True, "Resize: 800x600, 800x, x600, 50%, 800x600!, >, <, ^"),
    "-thumbnail": ("thumbnail", True, "Resize for thumbnails and strip metadata"),
    "-scale": ("scale", True, "Resize by averaging pixels"),
    "-sample": ("sample", True, "Resize by picking pixels"),
    "-extent": ("extent", True, "Set canvas size, padding or cropping with -gravity"),
    "-crop": ("crop", True, "Cut a region: WxH+X+Y"),
    "-shave": ("shave", True, "Cut this many pixels off every edge: WxH"),
    "-rotate": ("rotate", True, "Rotate by degrees, clockwise"),
    "-border": ("border", True, "Add a border: WxH"),
    "-blur": ("blur", True, "Blur: 0xSIGMA"),
    "-gaussian-blur": ("gaussian_blur", True, "Gaussian blur: 0xSIGMA"),
    "-sharpen": ("sharpen", True, "Sharpen: 0xSIGMA"),
    "-level": ("level", True, "Levels: black%,white%[,gamma]"),
    "-gamma": ("gamma", True, "Gamma correction"),
    "-brightness-contrast": ("brightness_contrast", True, "Brightness and contrast: BxC"),
    "-threshold": ("threshold", True, "Threshold: N%"),
    "-posterize": ("posterize", True, "Reduce to N levels per channel"),
    "-solarize": ("solarize", True, "Negate pixels above N%"),
    "-draw": ("draw", True, "Draw: 'rectangle x0,y0 x1,y1', 'circle', 'line', 'text x,y \"t\"'..."),
    "-annotate": ("annotate", True, "Text: -annotate +X+Y 'text'"),
    "-convolve": ("convolve", True, "Convolve with a 3x3 kernel: 'k1,...,k9'"),
    "-edge": ("edge", True, "Detect edges"),
    "-emboss": ("emboss", True, "Emboss"),
    "-layers": ("layers", True, "Layer operation: optimize, coalesce, merge, flatten"),
    "-format": ("format", True, "Output template: identify -format '%w x %h'"),
    "-tile": ("tile", True, "montage: tiles per row and column, e.g. 3x or 3x2"),
    "-label": ("label", True, "montage: label under each tile, e.g. '%f'"),
    "-title": ("title", True, "montage: title above the montage"),
    "-metric": ("metric", True, "compare: AE, RMSE, PSNR, MAE, MSE"),
    "-highlight-color": ("highlight", True, "compare: colour of differences"),
    "-dissolve": ("dissolve", True, "Overlay opacity in percent for -composite"),
    "-blend": ("blend", True, "composite: mix the two images, percent of the overlay"),
    "-watermark": ("watermark", True, "Overlay opacity in percent for -composite"),
    # операторы без значения
    "-flip": ("flip", False, "Mirror top to bottom"),
    "-flop": ("flop", False, "Mirror left to right"),
    "-transpose": ("transpose", False, "Mirror along the top-left diagonal"),
    "-transverse": ("transverse", False, "Mirror along the top-right diagonal"),
    "-negate": ("negate", False, "Invert colours"),
    "-strip": ("strip", False, "Remove profiles and comments"),
    "-trim": ("trim", False, "Cut away plain borders"),
    "-flatten": ("flatten", False, "Merge all images onto the background"),
    "-append": ("append", False, "Join images top to bottom (+append: left to right)"),
    "-auto-level": ("auto_level", False, "Stretch levels to the full range"),
    "-normalize": ("normalize", False, "Stretch contrast to the full range"),
    "-auto-orient": ("auto_orient", False, "Turn upright by the EXIF orientation"),
    "-monochrome": ("monochrome", False, "Convert to black and white"),
    "-separate": ("separate", False, "Split into one grey image per channel"),
    "-combine": ("combine", False, "Join grey images into one colour image"),
    "-coalesce": ("coalesce", False, "Full frames for an animation"),
    "-composite": ("composite", False, "Overlay the second image on the first"),
    "-ping": ("ping", False, "identify: read only the header"),
    "-verbose": ("verbose", False, "Print detailed information"),
    "-version": ("version", False, "Print version information"),
    "-quiet": ("quiet", False, "Suppress warnings"),
    "-adjoin": ("adjoin", False, "Join images into one multi-image file"),
}


def _флаги(имена):
    return [Flag(имя, param=ОПЦИИ[имя][0], takes_value=ОПЦИИ[имя][1],
                 description=ОПЦИИ[имя][2], repeatable=True) for имя in имена]


# Опции с плюсом движок флагами не считает — они приходят обычными словами.
ПЛЮС = {"+append", "+repage", "+adjoin", "+antialias", "+profile", "+gravity", "+level",
        "+dither", "+matte", "+set", "+write"}


def _слова(ctx, булевы=()):
    """ctx.written → [("opt", имя, значение) | ("word", текст)] в порядке написания.
    `булевы` — опции, которые у этой команды значения не берут (`composite -tile`)."""
    итог = []
    ждём_значение = None
    for с in ctx.written:
        if с.kind == "flag":
            имя = с.text if с.text in ОПЦИИ else next(
                (и for и, о in ОПЦИИ.items() if о[0] == с.param), с.text)
            if ОПЦИИ.get(имя, ("", False))[1] and имя not in булевы:
                ждём_значение = имя
            else:
                итог.append(("opt", имя, None))
        elif с.kind == "value" and ждём_значение:
            итог.append(("opt", ждём_значение, с.text))
            ждём_значение = None
        else:
            итог.append(("word", с.text))
    return итог


# ═════════════════════════ язык ImageMagick: исполнение ═════════════════════════

class Картинка:
    __slots__ = ("кадр", "формат", "имя", "задержка", "байт", "серая", "ориентация")

    def __init__(self, кадр, формат="png", имя="", задержка=None, байт=None, серая=False):
        self.байт = байт
        # Пометка EXIF, ещё НЕ применённая к пикселям (None — применять нечего). После
        # выпрямления пометка считается снятой, даже если в format_details она осталась.
        self.ориентация = None
        # Серый тип IM (xc:gray, xc:white…): пиксели хранятся цветными, чтобы цветное
        # рисование по ним не теряло цвет; серой картинка становится на выводе, если
        # серыми остались все пиксели. Рисование и текст тип сбрасывают — как у IM.
        self.серая = серая
        self.кадр = кадр
        self.формат = формат
        self.имя = имя
        self.задержка = задержка


ШРИФТЫ = (("serif", ("serif", "times", "georgia", "garamond", "palatino", "cambria", "stix",
                     "liberation-serif", "dejavu-serif", "noto-serif")),
          ("fancy", ("comic", "script", "brush", "hand", "fancy")),
          ("sans", ("sans", "arial", "helvetica", "verdana", "dejavu", "liberation",
                    "noto", "ubuntu", "roboto", "open", "calibri", "tahoma", "mono",
                    "courier")))


class Машина:
    """Список картинок и настройки — так, как их держит ImageMagick."""

    def __init__(self, прог, шрифты_файлов=None):
        self.текущее = ""
        self.прог = прог
        self.список = []
        self.н = {"fill": "black", "stroke": None, "strokewidth": 1.0, "pointsize": 12.0,
                  "font": None, "gravity": None, "background": "white",
                  "bordercolor": "#DFDFDF", "quality": None, "filter": None, "delay": None,
                  "loop": 0, "fuzz": 0.0, "compose": "Over", "channel": None,
                  "geometry": None, "size": None, "jpeg_size": None, "dissolve": None,
                  "adjoin": True}
        self.шрифты_файлов = шрифты_файлов or {}
        self.mi = _mi()

    # ── настройки ──

    def настройка(self, имя, значение):
        н = self.н
        if имя == "-fill":
            н["fill"] = значение
        elif имя == "-stroke":
            н["stroke"] = None if значение.lower() in ("none", "transparent") else значение
        elif имя == "-strokewidth":
            н["strokewidth"] = self._число(значение, имя)
        elif имя == "-pointsize":
            н["pointsize"] = self._число(значение, имя)
        elif имя == "-font":
            н["font"] = значение
        elif имя == "-gravity":
            if значение.lower() not in ТЯГОТЕНИЕ:
                raise Отказ(_ошибка(self.прог, "unrecognized gravity type", значение, ГДЕ["option"]))
            н["gravity"] = значение.lower()
        elif имя in ("-background", "-bordercolor"):
            _цвет(значение, self.прог)
            н[имя[1:]] = значение
        elif имя == "-quality":
            н["quality"] = self._число(значение, имя)
        elif имя == "-filter":
            н["filter"] = значение.lower()
        elif имя == "-delay":
            н["delay"] = int(self._число(значение.split("x")[0], имя))
        elif имя == "-loop":
            н["loop"] = int(self._число(значение, имя))
        elif имя == "-fuzz":
            н["fuzz"] = (self._число(значение.rstrip("%"), имя) / 100.0
                         if значение.endswith("%") else self._число(значение, имя) / 65535.0)
        elif имя == "-compose":
            н["compose"] = значение
        elif имя == "-channel":
            н["channel"] = значение
        elif имя == "-geometry":
            н["geometry"] = _геометрия(значение, self.прог)
        elif имя == "-size":
            н["size"] = _геометрия(значение, self.прог)
        elif имя == "-define":
            м = re.match(r"jpeg:size=(\d+)x(\d+)", значение)
            if м:
                н["jpeg_size"] = (int(м.group(1)), int(м.group(2)))
        elif имя == "-watermark":
            # IM: -watermark яркость[xнасыщенность] — составление Modulate, не прозрачность.
            части = значение.rstrip("%").split("x")
            н["watermark"] = (self._число(части[0], имя),
                              self._число(части[1], имя) if len(части) > 1 and части[1] else 100.0)
        elif имя in ("-dissolve", "-blend"):
            н["dissolve"] = self._число(значение.rstrip("%"), имя) / 100.0

    def _число(self, текст, имя):
        try:
            return float(текст)
        except (TypeError, ValueError):
            raise Отказ(_ошибка(self.прог, "invalid argument for option", "%s" % имя,
                                "error/convert.c/ConvertImageCommand/2432"))

    # ── входы ──

    def добавить(self, слово, данные_файла):
        """Слово-вход: имя файла (с [кадрами]), xc:, gradient:, label:, caption:, -."""
        м = re.match(r"^(xc|canvas|gradient|radial-gradient|label|caption|pattern):(.*)$", слово,
                     re.IGNORECASE)
        # Имя для текстов выгорания: у IM это вход (`photo.jpg`, у xc: — цвет), не выход.
        self.текущее = м.group(2) if м else _формат_имени(re.sub(r"\[[\d-]+\]$", "", слово))[1]
        if м:
            self._синтетика(м.group(1).lower(), м.group(2))
            return
        имя, кадры = слово, None
        мк = re.match(r"^(.*)\[(\d+)(?:-(\d+))?\]$", слово)
        if мк:
            имя = мк.group(1)
            кадры = list(range(int(мк.group(2)), int(мк.group(3) or мк.group(2)) + 1))
        формат, файл = _формат_имени(имя)
        данные = данные_файла(файл)
        for кадр, вид in декодировать(self.прог, файл, данные, кадры, self.н["jpeg_size"]):
            задержка = (кадр.duration_ms // 10) if (кадр.duration_ms or 0) > 0 else None
            о = _ориентация(кадр)
            if о and _автоповорот():
                кадр, о = _выпрямить(кадр, о), None
            картинка = Картинка(кадр, вид, файл, задержка, len(данные))
            картинка.ориентация = о
            self.список.append(картинка)

    def _синтетика(self, вид, арг):
        mi = self.mi
        г = self.н["size"]
        ш = int(г["w"]) if г and г["w"] else None
        в = int(г["h"]) if г and г["h"] else None
        if вид in ("xc", "canvas"):
            цвет = _цвет(арг or "white", self.прог)
            # Серый цвет у IM даёт серую картинку (identify: Grayscale, txt: gray).
            серый = цвет[3] == 255 and цвет[0] == цвет[1] == цвет[2]
            холст = mi.Canvas(ш or 1, в or 1, "bgra8" if цвет[3] < 255 else "bgr8")
            холст.graphics().fill(цвет)
            self.список.append(Картинка(холст.to_frame(), "png", вид + ":" + арг, серая=серый))
        elif вид in ("gradient", "radial-gradient"):
            части = арг.split("-", 1) if арг else ["white", "black"]
            а = _цвет(части[0] or "white", self.прог)
            б = _цвет(части[1] if len(части) > 1 and части[1] else "black", self.прог)
            ш, в = ш or 100, в or 100
            холст = mi.Canvas(ш, в, "bgra8")
            if вид == "gradient":
                кисть = mi.linear_brush([(0.0, а), (1.0, б)], (0, 0), (0, в))
            else:
                кисть = mi.radial_brush([(0.0, а), (1.0, б)], ш / 2, в / 2, max(ш, в) / 2)
            холст.graphics().fill(кисть)
            self.список.append(Картинка(mi.convert(холст.to_frame(), "bgr8"), "png", вид))
        elif вид in ("label", "caption"):
            self.список.append(Картинка(self._надпись(арг, ш, в, вид == "caption"), "png", вид))
        else:
            raise Отказ(_ошибка(self.прог, "no decode delegate for this image format",
                                вид.upper(), ГДЕ["decode"]))

    # ── текст ──

    def шрифт(self):
        mi = self.mi
        имя = self.н["font"]
        if not имя:
            return mi.Font("sans")
        if имя in self.шрифты_файлов:
            return self.шрифты_файлов[имя]
        низ = имя.lower()
        for семейство, приметы in ШРИФТЫ:
            if any(п in низ for п in приметы):
                return mi.Font(семейство, bold="bold" in низ, italic=("italic" in низ or "oblique" in низ))
        return mi.Font("sans")

    def _кегль(self):
        """pointsize ImageMagick при 72 dpi — это em в пикселях; у контурных шрифтов
        microimg `size` — тоже em. Пересчёта нет."""
        return max(1, int(round(self.н["pointsize"])))

    def _надпись(self, текст, ш, в, перенос):
        mi = self.mi
        текст = текст.replace("\\n", "\n")
        кегль = self._кегль() if (self.н["pointsize"] != 12.0 or not ш) else max(6, int((в or 20) * 0.6))
        метрика = mi.measure_text(текст, кегль, font=self.шрифт())
        ш = ш or max(1, int(метрика.advance_w) + 2)
        if перенос:
            # Высота caption — по строкам ПОСЛЕ переноса; лишнее при заданной высоте
            # обрезается краем, как у IM (без «…» и без выброса строк).
            метрика = mi.measure_wrapped(текст, ш, кегль, font=self.шрифт())
        в = в or max(1, int(метрика.advance_h) + 2)
        фон = _цвет(self.н["background"], self.прог)
        холст = mi.Canvas(ш, в, "bgra8" if фон[3] < 255 else "bgr8")
        g = холст.graphics()
        g.fill(фон)
        цвет = _цвет(self.н["fill"], self.прог)
        if перенос:
            гх = ТЯГОТЕНИЕ.get(self.н["gravity"] or "northwest", (0, 0))[0]
            g.text_rect(0, 0, ш, max(в, int(метрика.advance_h) + кегль), текст, кегль, цвет,
                        font=self.шрифт(), wrap="word", ellipsis=False, clip=False,
                        h_align=["left", "center", "right"][гх])
        else:
            гх, гу = ТЯГОТЕНИЕ.get(self.н["gravity"] or "northwest", (0, 0))
            g.text([0, ш / 2, ш][гх], [0, в / 2, в][гу], текст, кегль, цвет,
                   h_align=["left", "center", "right"][гх], v_align=["top", "middle", "bottom"][гу],
                   font=self.шрифт())
        return холст.to_frame()

    # ── операторы ──

    def над_всеми(self, f):
        for к in self.список:
            self.текущее = к.имя
            к.кадр = f(к.кадр)

    def оператор(self, имя, значение):
        mi = self.mi
        н = self.н
        if имя in ("-resize", "-thumbnail", "-scale", "-sample"):
            г = _геометрия(значение, self.прог)
            метод = {"-scale": "area", "-sample": "nearest"}.get(имя)
            фильтр = {"point": "nearest", "box": "area", "triangle": "bilinear",
                      "bilinear": "bilinear"}.get(н["filter"] or "")

            def f(к):
                ш, в = _размер_по_геометрии(к.width, к.height, г)
                if (ш, в) == (к.width, к.height):
                    return к
                м = метод or фильтр or ("area" if ш <= к.width and в <= к.height else "bilinear")
                return mi.resize(к, ш, в, method=м)
            self.над_всеми(f)
        elif имя == "-extent":
            г = _геометрия(значение, self.прог)
            def f(к):
                ш, в = int(г["w"] or к.width), int(г["h"] or к.height)
                return self._холст_вокруг(к, ш, в, г)
            self.над_всеми(f)
        elif имя == "-crop":
            self._вырезать(_геометрия(значение, self.прог))
        elif имя == "-shave":
            г = _геометрия(значение, self.прог)
            дш, дв = int(г["w"] or 0), int(г["h"] if г["h"] is not None else (г["w"] or 0))
            self.над_всеми(lambda к: mi.crop(к, (дш, дв, max(1, к.width - 2 * дш),
                                                   max(1, к.height - 2 * дв))))
        elif имя == "-rotate":
            угол = self._число(значение.rstrip("<>"), имя) % 360
            self.над_всеми(lambda к: self._повернуть(к, угол))
        elif имя == "-flip":
            self.над_всеми(mi.flip_v)
        elif имя == "-flop":
            self.над_всеми(mi.flip_h)
        elif имя == "-transpose":
            self.над_всеми(lambda к: mi.flip_h(mi.rotate90(к, times=1)))
        elif имя == "-transverse":
            self.над_всеми(lambda к: mi.flip_v(mi.rotate90(к, times=1)))
        elif имя == "-trim":
            допуск = н["fuzz"]
            self.над_всеми(lambda к: mi.trim(к, background="auto", tolerance=допуск))
        elif имя == "-border":
            г = _геометрия(значение, self.прог)
            дш = int(г["w"] or 0)
            дв = int(г["h"] if г["h"] is not None else дш)
            цвет = _цвет(н["bordercolor"], self.прог)
            self.над_всеми(lambda к: self._рамка(к, дш, дв, цвет))
        elif имя in ("-blur", "-gaussian-blur"):
            сигма = self._сигма(значение, имя)
            радиус = max(1, int(round(сигма * 1.6)))
            self.над_всеми(lambda к: self._кадр(mi.blur(mi.blur(mi.blur(к, радиус // 2 or 1),
                                                                  радиус // 2 or 1), радиус // 2 or 1)))
        elif имя == "-sharpen":
            self.над_всеми(lambda к: self._кадр(mi.convolve(к, [0, -1, 0, -1, 5, -1, 0, -1, 0],
                                                             offset=0.5)))
        elif имя == "-emboss":
            self.над_всеми(lambda к: self._кадр(mi.convolve(к, [-2, -1, 0, -1, 1, 1, 0, 1, 2],
                                                             offset=0.5)))
        elif имя == "-edge":
            self.над_всеми(lambda к: mi.convert(self._кадр(mi.sobel(к)), к.pixel_format
                                                if not к.pixel_format.startswith("gray") else "gray8"))
        elif имя == "-convolve":
            try:
                ядро = [float(ч) for ч in re.split(r"[ ,]+", значение.strip()) if ч]
            except ValueError:
                ядро = []
            if len(ядро) != 9:
                raise Отказ(_ошибка(self.прог, "unable to parse kernel string", значение,
                                    "error/morphology.c/ParseKernelArray/473"))
            self.над_всеми(lambda к: self._кадр(mi.convolve(к, ядро, offset=0.5)))
        elif имя == "-negate":
            self.над_всеми(lambda к: mi.apply_curve(к, [(0.0, 1.0), (1.0, 0.0)]))
        elif имя == "-level":
            self._уровни(значение)
        elif имя == "-gamma":
            g = self._число(значение, имя)
            if g > 0:
                self.над_всеми(lambda к: mi.gamma_filter(к, 1.0 / g))
        elif имя == "-brightness-contrast":
            части = re.split(r"[x,]", значение)
            я = self._число(части[0], имя) if части and части[0] else 0.0
            к_ = self._число(части[1], имя) if len(части) > 1 and части[1] else 0.0
            if я:
                self.над_всеми(lambda к: mi.brightness(к, я / 100.0))
            if к_:
                self.над_всеми(lambda к: mi.contrast(к, max(-0.99, min(0.99, к_ / 100.0))))
        elif имя in ("-auto-level", "-normalize"):
            self.над_всеми(self._растянуть)
        elif имя == "-threshold":
            доля = (self._число(значение.rstrip("%"), имя) / 100.0 if значение.endswith("%")
                    else self._число(значение, имя) / 65535.0)
            self.над_всеми(lambda к: mi.threshold(к, level=max(0.0, min(1.0, доля))))
        elif имя == "-monochrome":
            self.над_всеми(lambda к: mi.convert(mi.threshold(к, level=0.5), "gray8"))
        elif имя == "-posterize":
            n = max(2, int(self._число(значение, имя)))
            точки = []
            for i in range(256):
                x = i / 255.0
                точки.append((x, round(x * (n - 1)) / (n - 1)))
            self.над_всеми(lambda к: mi.apply_curve(к, точки))
        elif имя == "-solarize":
            порог = (self._число(значение.rstrip("%"), имя) / 100.0 if значение.endswith("%")
                     else self._число(значение, имя) / 65535.0)
            точки = [(i / 255.0, (1 - i / 255.0) if i / 255.0 > порог else i / 255.0) for i in range(256)]
            self.над_всеми(lambda к: mi.apply_curve(к, точки))
        elif имя in ("-colorspace", "-type"):
            if значение.lower() in ("gray", "grayscale", "lineargray", "rec601luma", "rec709luma"):
                self.над_всеми(lambda к: mi.convert(к, "gray8" if not к.pixel_format.endswith("16")
                                                    else "gray16"))
            elif значение.lower() in ("srgb", "rgb", "truecolor"):
                self.над_всеми(lambda к: mi.convert(к, "bgr8") if к.pixel_format.startswith("gray") else к)
            elif значение.lower() in ("truecoloralpha", "truecolormatte"):
                self.над_всеми(lambda к: mi.convert(к, "bgra8"))
            elif значение.lower() == "bilevel":
                self.над_всеми(lambda к: mi.convert(mi.threshold(к, level=0.5), "gray8"))
        elif имя == "-alpha":
            в = значение.lower()
            if в in ("off", "deactivate", "disassociate"):
                self.над_всеми(lambda к: mi.convert(к, "bgr8") if к.pixel_format == "bgra8" else к)
            elif в == "remove":
                фон = _цвет(н["background"], self.прог)
                self.над_всеми(lambda к: _на_фон(к, фон[:3] + (255,)) if к.pixel_format.endswith("a8") else к)
            elif в in ("on", "set", "activate", "opaque"):
                self.над_всеми(lambda к: mi.force_opaque(_в_bgra(к)))
            elif в == "transparent":
                self.над_всеми(lambda к: mi.fill_channels(_в_bgra(к), a=0))
        elif имя == "-draw":
            self._рисовать(значение)
        elif имя == "-annotate":
            raise AssertionError("annotate разбирается выше: ему нужно второе слово")
        elif имя == "-auto-orient":
            # Нужен, когда автоповорот выключен настройкой; иначе снимок уже прямой.
            for к in self.список:
                if к.ориентация:
                    к.кадр, к.ориентация = _выпрямить(к.кадр, к.ориентация), None
        elif имя in ("-strip", "-coalesce", "-quiet", "-depth", "-units",
                     "-interlace", "-sampling-factor", "-density", "-limit", "-dispose",
                     "-ping", "-verbose"):
            if имя == "-depth":
                н["depth"] = int(self._число(значение, имя))
        elif имя == "-layers":
            if значение.lower() in ("flatten", "merge", "mosaic"):
                self.последовательность("-flatten")
        else:
            raise AssertionError(имя)

    def _кадр(self, x):
        return x.to_frame() if hasattr(x, "to_frame") else x

    def _сигма(self, значение, имя):
        части = значение.split("x")
        if len(части) == 2:
            return self._число(части[1], имя)
        return max(0.5, self._число(части[0], имя) / 2.0)

    def _уровни(self, значение):
        mi = self.mi
        части = [ч for ч in значение.split(",")]

        def доля(ч, по_умолчанию):
            ч = ч.strip()
            if not ч:
                return по_умолчанию
            if ч.endswith("%"):
                return float(ч[:-1]) / 100.0
            v = float(ч)
            return v / 65535.0 if v > 1.0 else v
        try:
            ч = доля(части[0], 0.0)
            б = доля(части[1], 1.0) if len(части) > 1 else 1.0 - ч
            г = float(части[2]) if len(части) > 2 and части[2].strip() else 1.0
        except ValueError:
            raise Отказ(_ошибка(self.прог, "invalid argument for option", "-level", ГДЕ["option"]))
        self.над_всеми(lambda к: mi.levels(к, in_black=ч, in_white=max(ч + 1e-6, б), gamma=г))

    def _растянуть(self, к):
        mi = self.mi
        крайние = mi.channel_stats(к)
        низ = min(v[0] for кл, v in крайние.items() if кл not in ("a",))
        верх = max(v[1] for кл, v in крайние.items() if кл not in ("a",))
        делитель = 65535.0 if к.pixel_format.endswith("16") else 255.0
        if верх <= низ:
            return к
        return mi.levels(к, in_black=низ / делитель, in_white=верх / делитель)

    def _холст_вокруг(self, к, ш, в, г):
        mi = self.mi
        фон = _цвет(self.н["background"], self.прог)
        формат = "bgra8" if (фон[3] < 255 or к.pixel_format.endswith("a8")) else "bgr8"
        холст = mi.Canvas(ш, в, формат)
        графика = холст.graphics()
        графика.fill(фон)
        x, y = _место(self.н["gravity"], ш, в, к.width, к.height,
                      int(г["x"]) if г and г["has_xy"] else 0, int(г["y"]) if г and г["has_xy"] else 0)
        if self.н["gravity"] is None and г and г["has_xy"]:
            x, y = -int(г["x"]), -int(г["y"])
        графика.alpha_blit(mi.Canvas.from_frame(_в_bgra(к)), x, y)
        return холст.to_frame()

    def _рамка(self, к, дш, дв, цвет):
        mi = self.mi
        формат = "bgra8" if к.pixel_format.endswith("a8") or цвет[3] < 255 else "bgr8"
        холст = mi.Canvas(к.width + 2 * дш, к.height + 2 * дв, формат)
        графика = холст.graphics()
        графика.fill(цвет)
        графика.alpha_blit(mi.Canvas.from_frame(_в_bgra(к)), дш, дв)
        return холст.to_frame()

    def _вырезать(self, г):
        mi = self.mi
        новые = []
        for к in self.список:
            ш, в = int(г["w"] or к.кадр.width), int(г["h"] or к.кадр.height)
            if г["pct"]:
                ш = max(1, int(к.кадр.width * (г["w"] or 100) / 100))
                в = max(1, int(к.кадр.height * (г["h"] or г["w"] or 100) / 100))
            if г["has_xy"] or г["pct"]:
                x, y = _место(self.н["gravity"], к.кадр.width, к.кадр.height, ш, в, int(г["x"]), int(г["y"]))
                if self.н["gravity"] is None:
                    x, y = int(г["x"]), int(г["y"])
                x0, y0 = max(0, x), max(0, y)
                x1, y1 = min(к.кадр.width, x + ш), min(к.кадр.height, y + в)
                if x1 <= x0 or y1 <= y0:
                    continue
                новые.append(Картинка(mi.crop(к.кадр, (x0, y0, x1 - x0, y1 - y0)), к.формат, к.имя, к.задержка, серая=к.серая))
                continue
            for y in range(0, к.кадр.height, в):
                for x in range(0, к.кадр.width, ш):
                    кш, кв = min(ш, к.кадр.width - x), min(в, к.кадр.height - y)
                    новые.append(Картинка(mi.crop(к.кадр, (x, y, кш, кв)), к.формат, к.имя, к.задержка, серая=к.серая))
        self.список = новые

    def _повернуть(self, к, угол):
        mi = self.mi
        if угол in (90.0, 180.0, 270.0):
            return mi.rotate90(к, times=int(угол // 90))
        if угол == 0:
            return к
        import math
        р = math.radians(угол)
        # Как у ImageMagick (поворот тремя сдвигами): описанная рамка, округлённая, и ещё два
        # пикселя — 640×480 на 30° даёт 796×738, сверено с эталоном.
        ш = int(math.floor(abs(к.width * math.cos(р)) + abs(к.height * math.sin(р)) + 0.5)) + 2
        в = int(math.floor(abs(к.width * math.sin(р)) + abs(к.height * math.cos(р)) + 0.5)) + 2
        фон = _цвет(self.н["background"], self.прог)
        # ⚠ draw_image требует одинаковых форматов источника и холста — рисуем в bgra8.
        холст = mi.Canvas(ш, в, "bgra8")
        графика = холст.graphics()
        графика.fill(фон)
        графика.draw_image_at(mi.Canvas.from_frame(_в_bgra(к)), ш / 2.0, в / 2.0, 1.0, угол,
                              sampling="bilinear", edge="transparent")
        итог = холст.to_frame()
        if фон[3] == 255 and not к.pixel_format.endswith("a8"):
            итог = mi.convert(итог, "bgr8")
        return итог

    # ── рисование ──

    def _кисть(self, имя):
        значение = self.н[имя]
        if значение is None:
            return None
        цвет = _цвет(значение, self.прог)
        return None if цвет[3] == 0 else цвет

    def _рисовать(self, команда):
        for к in self.список:
            к.кадр = self._рисовать_на(к.кадр, команда)
            к.серая = False

    def _рисовать_на(self, кадр, команда):
        mi = self.mi
        холст = mi.Canvas.from_frame(кадр)
        g = холст.graphics()
        заливка = self._кисть("fill")
        обводка = self._кисть("stroke")
        толщина = self.н["strokewidth"]
        м = re.match(r"\s*([a-zA-Z-]+)\s*(.*)$", команда, re.S)
        if not м:
            raise Отказ(_ошибка(self.прог, "non-conforming drawing primitive definition", команда,
                                "error/draw.c/RenderMVGContent/4495"))
        примитив, хвост = м.group(1).lower(), м.group(2).strip()
        if примитив == "text":
            мт = re.match(r"(-?[\d.]+)\s*,\s*(-?[\d.]+)\s+(['\"]?)(.*)\3\s*$", хвост, re.S)
            if not мт:
                raise Отказ(_ошибка(self.прог, "non-conforming drawing primitive definition",
                                    "text", "error/draw.c/RenderMVGContent/4495"))
            self._текст_на(g, холст, float(мт.group(1)), float(мт.group(2)), мт.group(4), заливка)
            return холст.to_frame()
        if примитив == "path":
            мп = re.match(r"(['\"])(.*)\1\s*$", хвост, re.S)
            d = мп.group(2) if мп else хвост
            if заливка:
                g.fill_path(d, заливка)
            if обводка:
                g.path(d, mi.Pen(обводка, thickness=толщина))
            return холст.to_frame()
        числа = [float(ч) for ч in re.findall(r"-?\d+(?:\.\d+)?", хвост)]
        пары = list(zip(числа[0::2], числа[1::2]))
        try:
            if примитив == "point":
                g.pset(int(числа[0]), int(числа[1]), заливка or (0, 0, 0, 255))
            elif примитив == "line":
                g.line(числа[0], числа[1], числа[2], числа[3], mi.Pen(обводка or заливка or (0, 0, 0, 255), thickness=толщина))
            elif примитив in ("rectangle", "roundrectangle"):
                x0, y0, x1, y1 = числа[:4]
                if заливка:
                    if примитив == "rectangle":
                        g.fill_rect(x0, y0, x1 - x0 + 1, y1 - y0 + 1, заливка)
                    else:
                        r = числа[4] if len(числа) > 4 else 5
                        g.fill_path(_скруглённый(x0, y0, x1 + 1, y1 + 1, r), заливка)
                if обводка:
                    g.rect(x0, y0, x1 - x0 + 1, y1 - y0 + 1, mi.Pen(обводка, thickness=толщина))
            elif примитив == "circle":
                cx, cy, px, py = числа[:4]
                r = ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5
                if заливка:
                    g.ellipse(cx - r, cy - r, 2 * r, 2 * r, заливка)
                if обводка:
                    g.ellipse_outline(cx - r, cy - r, 2 * r, 2 * r, mi.Pen(обводка, thickness=толщина))
            elif примитив == "ellipse":
                cx, cy, rx, ry = числа[:4]
                if заливка:
                    g.ellipse(cx - rx, cy - ry, 2 * rx, 2 * ry, заливка)
                if обводка:
                    g.ellipse_outline(cx - rx, cy - ry, 2 * rx, 2 * ry, mi.Pen(обводка, thickness=толщина))
            elif примитив in ("polygon", "polyline"):
                if примитив == "polygon" and заливка:
                    g.fill_polygon(пары, заливка)
                if обводка or (примитив == "polyline" and заливка):
                    g.polyline(пары, mi.Pen(обводка or заливка, thickness=толщина),
                               closed=примитив == "polygon")
            else:
                raise Отказ(_ошибка(self.прог, "non-conforming drawing primitive definition",
                                    примитив, "error/draw.c/RenderMVGContent/4495"))
        except IndexError:
            raise Отказ(_ошибка(self.прог, "non-conforming drawing primitive definition",
                                примитив, "error/draw.c/RenderMVGContent/4495"))
        return холст.to_frame()

    def _текст_на(self, g, холст, x, y, текст, заливка, угол=0.0):
        mi = self.mi
        кегль = self._кегль()
        шрифт = self.шрифт()
        метрика = mi.measure_text(текст, кегль, font=шрифт)
        тш, тв = метрика.advance_w, метрика.advance_h
        гравитация = self.н["gravity"]
        if гравитация and гравитация not in ("none", "forget"):
            left, top = _место(гравитация, холст.width, холст.height, int(тш), int(тв), int(x), int(y))
        else:
            # Без тяготения ImageMagick ставит в (x, y) БАЗОВУЮ линию первой строки.
            left, top = int(x), int(round(y - метрика.ascent))
        g.text(left, top, текст, кегль, заливка or (0, 0, 0, 255), font=шрифт,
               outline_color=self._кисть("stroke"),
               outline_width=int(self.н["strokewidth"]) if self._кисть("stroke") else 0)

    def аннотация(self, геометрия, текст):
        г = _геометрия(геометрия, self.прог)
        for к in self.список:
            холст = self.mi.Canvas.from_frame(к.кадр)
            g = холст.graphics()
            self._текст_на(g, холст, г["x"], г["y"], текст, self._кисть("fill"))
            к.кадр = холст.to_frame()
            к.серая = False

    # ── последовательности ──

    def последовательность(self, имя):
        mi = self.mi
        if not self.список:
            return
        if имя in ("-append", "+append"):
            вдоль = имя == "+append"
            кадры = [к.кадр for к in self.список]
            ш = sum(к.width for к in кадры) if вдоль else max(к.width for к in кадры)
            в = max(к.height for к in кадры) if вдоль else sum(к.height for к in кадры)
            фон = _цвет(self.н["background"], self.прог)
            формат = "bgra8" if any(к.pixel_format.endswith("a8") for к in кадры) else "bgr8"
            холст = mi.Canvas(ш, в, формат)
            g = холст.graphics()
            g.fill(фон)
            позиция = 0
            for к in кадры:
                if вдоль:
                    g.alpha_blit(mi.Canvas.from_frame(_в_bgra(к)), позиция, 0)
                    позиция += к.width
                else:
                    g.alpha_blit(mi.Canvas.from_frame(_в_bgra(к)), 0, позиция)
                    позиция += к.height
            первая = self.список[0]
            self.список = [Картинка(холст.to_frame(), первая.формат, первая.имя)]
        elif имя == "-flatten":
            основа = self.список[0].кадр
            фон = _цвет(self.н["background"], self.прог)
            холст = mi.Canvas(основа.width, основа.height, "bgr8" if фон[3] == 255 else "bgra8")
            g = холст.graphics()
            g.fill(фон)
            for к in self.список:
                g.alpha_blit(mi.Canvas.from_frame(_в_bgra(к.кадр)), 0, 0)
            первая = self.список[0]
            self.список = [Картинка(холст.to_frame(), первая.формат, первая.имя)]
        elif имя == "-composite":
            if len(self.список) < 2:
                raise Отказ(_ошибка(self.прог, "no images defined", "-composite", ГДЕ["noimages"]))
            низ, верх = self.список[0], self.список[1]
            # Третья картинка — маска смешивания относительно низа, как у IM.
            маска = self.список[2].кадр if len(self.список) > 2 else None
            self.список = [Картинка(self._наложить(низ.кадр, верх.кадр, маска), низ.формат, низ.имя)] \
                + self.список[3 if маска is not None else 2:]
        elif имя == "-separate":
            новые = []
            каналы = (self.н["channel"] or "RGB").upper()
            for к in self.список:
                for буква in каналы:
                    if буква in "RGBA" and (буква != "A" or к.кадр.pixel_format.endswith("a8")):
                        новые.append(Картинка(mi.extract_channel(к.кадр, буква.lower()), к.формат, к.имя))
            self.список = новые
        elif имя == "-combine":
            серые = [mi.convert(к.кадр, "gray8") for к in self.список[:4]]
            while len(серые) < 3:
                серые.append(серые[-1])
            порядок = [серые[2], серые[1], серые[0]] + серые[3:4]
            self.список = [Картинка(mi.merge_channels(порядок, "bgra8" if len(порядок) == 4 else "bgr8"),
                                    self.список[0].формат, self.список[0].имя)]

    def _маска_под(self, маска, x, y, ш, в):
        return _маска_под_(self.mi, маска, x, y, ш, в)

    def _наложить(self, низ, верх, маска=None):
        mi = self.mi
        г = self.н["geometry"]
        x, y = _место(self.н["gravity"], низ.width, низ.height, верх.width, верх.height,
                      int(г["x"]) if г else 0, int(г["y"]) if г else 0)
        if г and (г["w"] or г["h"]):
            ш, в = _размер_по_геометрии(верх.width, верх.height, г)
            верх = mi.resize(верх, ш, в)
            x, y = _место(self.н["gravity"], низ.width, низ.height, ш, в, int(г["x"]), int(г["y"]))
        if self.н.get("watermark"):
            return _модуляция(mi, низ, верх, x, y, *self.н["watermark"])
        способ = (self.н["compose"] or "Over").lower()
        if способ in ("multiply", "difference", "plus", "minus", "minus_dst", "minus_src") \
                and (верх.width, верх.height) == (низ.width, низ.height):
            a = _в_bgra(низ)
            b = _в_bgra(верх)
            f = {"multiply": mi.multiply, "difference": mi.difference, "plus": mi.add}.get(способ)
            if f is None:
                return self._кадр(mi.subtract(a, b, absolute=False))
            return self._кадр(f(a, b))
        холст = mi.Canvas.from_frame(_в_bgra(низ))
        покрытие = None
        if маска is not None:
            покрытие = self._маска_под(маска, x, y, верх.width, верх.height)
        холст.graphics().alpha_blit(mi.Canvas.from_frame(_в_bgra(верх)), x, y,
                                    opacity=self.н["dissolve"] if self.н["dissolve"] is not None else 1.0,
                                    mask=покрытие)
        итог = холст.to_frame()
        return итог if низ.pixel_format.endswith("a8") else mi.convert(итог, "bgr8")


def _модуляция(mi, низ, верх, x, y, яркость, насыщенность):
    """ModulateComposite IM 6 (`composite -watermark Я[xН]`), сверено с IM по пикселям.
    Основа — в HCL (яркость Rec.601); сдвиг — по яркости накладки (Rec.709, альфа не в счёт):
    L += Я% · (I − ½)/½, C *= Н%."""
    основа = mi.convert(низ, "bgra8") if низ.pixel_format != "bgra8" else низ
    д = bytearray(основа.data)
    н = bytes(mi.convert(верх, "bgra8").data)
    ш, вш = основа.width, верх.width
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(ш, x + вш), min(основа.height, y + верх.height)
    к_ярк, к_хр = яркость / 100.0, насыщенность / 100.0

    def байт(v):
        return 0 if v <= 0 else (255 if v >= 1 else int(v * 255 + 0.5))

    for yy in range(y0, y1):
        for xx in range(x0, x1):
            j = 4 * ((yy - y) * вш + (xx - x))
            сдвиг = (0.212656 * н[j + 2] + 0.715158 * н[j + 1] + 0.072186 * н[j]) / 255.0 - 0.5
            if not сдвиг:
                continue
            i = 4 * (yy * ш + xx)
            r, g, b = д[i + 2] / 255.0, д[i + 1] / 255.0, д[i] / 255.0
            наиб = max(r, g, b)
            c = наиб - min(r, g, b)
            if c == 0:
                h = 0.0
            elif r == наиб:
                h = ((g - b) / c + 6.0) % 6.0
            elif g == наиб:
                h = (b - r) / c + 2.0
            else:
                h = (r - g) / c + 4.0
            l = 0.298839 * r + 0.586811 * g + 0.114350 * b + к_ярк * сдвиг / 0.5
            c *= к_хр
            xк = c * (1.0 - abs(h % 2.0 - 1.0))
            r = g = b = 0.0
            if h < 1:
                r, g = c, xк
            elif h < 2:
                r, g = xк, c
            elif h < 3:
                g, b = c, xк
            elif h < 4:
                g, b = xк, c
            elif h < 5:
                r, b = xк, c
            else:
                r, b = c, xк
            m = l - (0.298839 * r + 0.586811 * g + 0.114350 * b)
            д[i], д[i + 1], д[i + 2] = байт(b + m), байт(g + m), байт(r + m)
    холст = mi.Canvas(ш, основа.height, "bgra8")
    холст.data[:] = д
    итог = холст.to_frame()
    return итог if низ.pixel_format.endswith("a8") else mi.convert(итог, "bgr8")


def _маска_под_(mi, маска, x, y, ш, в):
    """Кусок маски (координаты низа) под накладываемой картинкой: серый, ш×в; вне маски — 0."""
    серая = mi.convert(маска, "gray8")
    холст = mi.Canvas(ш, в, "gray8")
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(серая.width, x + ш), min(серая.height, y + в)
    if x1 > x0 and y1 > y0:
        кусок = mi.crop(серая, (x0, y0, x1 - x0, y1 - y0))
        холст.graphics().alpha_blit(mi.Canvas.from_frame(кусок), x0 - x, y0 - y)
    return холст


def _скруглённый(x0, y0, x1, y1, r):
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    return ("M %g %g H %g A %g %g 0 0 1 %g %g V %g A %g %g 0 0 1 %g %g H %g A %g %g 0 0 1 %g %g "
            "V %g A %g %g 0 0 1 %g %g Z" % (x0 + r, y0, x1 - r, r, r, x1, y0 + r, y1 - r, r, r,
                                            x1 - r, y1, x0 + r, r, r, x0, y1 - r, y0 + r, r, r,
                                            x0 + r, y0))


# ═════════════════════════ общее для команд ImageMagick ═════════════════════════

ИСТОЧНИК_СИНТЕТИКИ = re.compile(r"^(xc|canvas|gradient|radial-gradient|label|caption|pattern|null):",
                                re.IGNORECASE)
РАСШИРЕНИЯ_ШРИФТОВ = (".ttf", ".otf", ".ttc", ".otc")


def _файл_из_слова(слово):
    """Слово-вход → имя файла для чтения, или None (синтетика, stdin)."""
    if ИСТОЧНИК_СИНТЕТИКИ.match(слово):
        return None
    м = re.match(r"^(.*)\[\d+(?:-\d+)?\]$", слово)
    if м:
        слово = м.group(1)
    _, файл = _формат_имени(слово)
    return None if файл == "-" else файл


async def _прочитать_всё(ctx, имена):
    """Имена → {имя: байты | ("error", вид)}. Одним обменом со стороной хозяина."""
    имена = [и for и in dict.fromkeys(имена) if и]
    if not имена:
        return {}
    ответы = await ctx.channel.call("read", имена)
    return {и: (о["bytes"] if "bytes" in о else ("error", о["error"])) for и, о in zip(имена, ответы)}


def _данные(прог, прочитано, ctx):
    def взять(файл):
        if файл == "-":
            return ctx.data
        д = прочитано.get(файл)
        if д is None or isinstance(д, tuple):
            причина = "Permission denied" if (д and д[1] == "denied") else "No such file or directory"
            raise Отказ("%s: unable to open image `%s': %s @ %s.\n"
                        % (ПРЕФИКС[прог], файл, причина, ГДЕ["open"]))
        return д
    return взять


def _шрифты(прог, слова, прочитано):
    """Файлы шрифтов из -font → объекты microimg. Нечитаемый — встроенное семейство."""
    mi = _mi()
    итог = {}
    for с in слова:
        if с[0] == "opt" and с[1] == "-font" and с[2] and с[2].lower().endswith(РАСШИРЕНИЯ_ШРИФТОВ):
            д = прочитано.get(с[2])
            if isinstance(д, (bytes, bytearray)):
                try:
                    итог[с[2]] = mi.Font.from_bytes(bytes(д))
                except Exception:
                    pass
    return итог


async def _записать_картинки(ctx, прог, имя, список, н):
    """Список картинок → файл(ы) или stdout. Возвращает код."""
    формат, файл = _формат_имени(имя)
    if not список:
        raise Отказ(_ошибка(прог, "no images defined", имя, ГДЕ["noimages"]))
    if файл == "-":
        формат = формат if формат and формат != "-" else ИМЯ_ФОРМАТА.get(список[0].формат, "PNG")
    if not формат or формат not in РАСШИРЕНИЕ_В_ФОРМАТ.values() and формат not in ПИШЕМЫЕ \
            and формат not in ("INFO", "TXT"):
        формат = ИМЯ_ФОРМАТА.get(список[0].формат, "PNG")
    if формат == "INFO":
        ctx.write("".join(_строка_info(к, i, len(список)) for i, к in enumerate(список)))
        return 0
    if формат == "TXT":
        данные = "".join(_в_txt(к, н.get("depth")) for к in список).encode()
        if файл == "-":
            ctx.write(данные)
            return 0
        беды = await ctx.channel.call("write", [{"path": файл, "bytes": данные}])
        if беды and беды[0]:
            raise Отказ("%s: unable to open image `%s': %s @ %s.\n"
                        % (ПРЕФИКС[прог], файл, беды[0], ГДЕ["write"]))
        return 0
    кадры = [_к_выводу(к) for к in список]
    if len(кадры) > 1 and формат not in ("GIF", "APNG") and н.get("adjoin", True) is not None:
        имена = [_пронумеровать(файл, i) for i in range(len(кадры))]
        задания = [{"path": и, "bytes": кодировать(прог, формат, [к], н.get("quality"))}
                   for и, к in zip(имена, кадры)]
    else:
        задержка = н.get("delay")
        if задержка is None and any(к.задержка for к in список):
            задержка = None
        данные = кодировать(прог, формат, кадры, н.get("quality"), задержка, н.get("loop", 0))
        if файл == "-":
            ctx.write(данные)
            return 0
        задания = [{"path": файл, "bytes": данные}]
    беды = await ctx.channel.call("write", задания)
    for з, б in zip(задания, беды):
        if б:
            текст = "%s: unable to open image `%s': %s @ %s.\n" % (ПРЕФИКС[прог], з["path"], б, ГДЕ["write"])
            if формат == "PNG":
                текст += _ошибка(прог, "WriteBlob Failed", з["path"], ГДЕ["writepng"])
            raise Отказ(текст)
    return 0


def _к_выводу(к):
    """Кадр для записи: картинка серого типа с серыми пикселями пишется серой."""
    кадр = к.кадр
    if к.серая and кадр.pixel_format == "bgr8":
        д = bytes(кадр.data)
        if д[0::3] == д[1::3] == д[2::3]:
            return _mi().convert(кадр, "gray8")
    return кадр


СИНТЕТИКА = ("xc:", "canvas:", "gradient", "radial-gradient", "label", "caption", "pattern")


def _глубина(к, глубина):
    """Глубина вывода IM Q16: файл — его глубина; синтетика — 16 бит; -depth решает."""
    if глубина:
        return 16 if глубина > 8 else 8
    if к.имя.lower().startswith(СИНТЕТИКА) or к.кадр.pixel_format.endswith("16"):
        return 16
    return 8


def _в_txt(к, глубина):
    """`txt:` — перечень пикселей IM: заголовок и строка на пиксель с именем цвета."""
    mi = _mi()
    кадр = _к_выводу(к)
    серый = кадр.pixel_format.startswith("gray")
    альфа = кадр.pixel_format.endswith("a8") or кадр.pixel_format.endswith("a16")
    if серый and not альфа:
        байты, шаг = bytes(mi.convert(кадр, "gray8").data), 1
    else:
        байты, шаг = bytes(mi.convert(кадр, "bgra8").data), 4
    б16 = _глубина(к, глубина) == 16
    макс = 65535 if б16 else 255
    пространство = "gray" if серый and not альфа else ("srgba" if альфа else "srgb")
    строки = ["# ImageMagick pixel enumeration: %d,%d,%d,%s\n" % (кадр.width, кадр.height, макс, пространство)]
    ш = кадр.width
    for i in range(кадр.width * кадр.height):
        if шаг == 1:
            v = байты[i]
            r = g = b = v
            a = 255
        else:
            b, g, r, a = байты[4 * i:4 * i + 4]
        чис = [r, g, b] + ([a] if альфа else [])
        if б16:
            значения = ",".join(str(x * 257) for x in чис)
            шестн = "".join("%04X" % (x * 257) for x in чис)
        else:
            значения = ",".join(str(x) for x in чис)
            шестн = "".join("%02X" % x for x in чис)
        if пространство == "gray":
            имя = "gray(%d)" % r
        elif альфа:
            имя = "srgba(%d,%d,%d,%s)" % (r, g, b, ("%.6g" % (a / 255.0)))
        else:
            имя = ИМЯ_ПО_ЦВЕТУ.get("%02x%02x%02x" % (r, g, b)) or "srgb(%d,%d,%d)" % (r, g, b)
        строки.append("%d,%d: (%s)  #%s  %s\n" % (i % ш, i // ш, значения, шестн, имя))
    return "".join(строки)


def _строка_info(к, индекс, всего):
    """`info:` — строка identify о картинке в её нынешнем виде (имя и формат — исходные)."""
    кадр = _к_выводу(к)
    синтетика = к.имя.lower().startswith(СИНТЕТИКА)
    формат = к.имя.split(":", 1)[0].upper() if синтетика else ИМЯ_ФОРМАТА.get(к.формат, (к.формат or "").upper())
    серый = кадр.pixel_format.startswith("gray")
    метка = "%s[%d]" % (к.имя, индекс) if всего > 1 else к.имя
    хвост = (" " + _размер_файла(к.байт)) if к.байт else ""
    return "%s %s %dx%d %dx%d+0+0 %d-bit %s%s 0.000u 0:00.000\n" % (
        метка, формат, кадр.width, кадр.height, кадр.width, кадр.height, _глубина(к, None),
        "Grayscale Gray" if серый else "sRGB", хвост)


def _пронумеровать(файл, i):
    """`out.png` → `out-0.png`, как ImageMagick пишет несколько картинок в один формат."""
    if "%d" in файл:
        return файл.replace("%d", str(i))
    м = re.search(r"%0(\d)d", файл)
    if м:
        return файл.replace(м.group(0), str(i).zfill(int(м.group(1))))
    основа, расш = posixpath.splitext(файл)
    return "%s-%d%s" % (основа, i, расш)


def _исполнить(машина, слова, взять, начало=0, конец=None):
    """Пройти слова: входы, настройки, операторы, последовательности — по порядку."""
    i = начало
    конец = len(слова) if конец is None else конец
    while i < конец:
        с = слова[i]
        i += 1
        if с[0] == "word":
            текст = с[1]
            if текст in ПЛЮС:
                if текст == "+append":
                    машина.последовательность("+append")
                elif текст == "+adjoin":
                    машина.н["adjoin"] = None
                elif текст in ("+profile", "+set") and i < конец and слова[i][0] == "word":
                    i += 1
                continue
            машина.добавить(текст, взять)
            continue
        _, имя, значение = с
        if имя == "-annotate":
            текст = ""
            if i < конец and слова[i][0] == "word":
                текст = слова[i][1]
                i += 1
            машина.аннотация(значение, текст)
        elif имя == "-limit":
            if i < конец and слова[i][0] == "word":
                i += 1
        elif имя in ("-append", "-flatten", "-composite", "-separate", "-combine"):
            машина.последовательность(имя)
        elif имя in ОПЕРАТОРЫ:
            машина.оператор(имя, значение)
        else:
            машина.настройка(имя, значение)


ОПЕРАТОРЫ = {"-resize", "-thumbnail", "-scale", "-sample", "-extent", "-crop", "-shave",
             "-rotate", "-flip", "-flop", "-transpose", "-transverse", "-trim", "-border",
             "-blur", "-gaussian-blur", "-sharpen", "-emboss", "-edge", "-convolve", "-negate",
             "-level", "-gamma", "-brightness-contrast", "-auto-level", "-normalize",
             "-threshold", "-monochrome", "-posterize", "-solarize", "-colorspace", "-type",
             "-alpha", "-draw", "-strip", "-coalesce", "-auto-orient", "-layers", "-quiet",
             "-depth", "-units", "-interlace", "-sampling-factor", "-density", "-dispose",
             "-ping", "-verbose"}

ОБЩИЕ_ОПЦИИ = [и for и in ОПЦИИ if и not in ("-format", "-blend", "-tile", "-label", "-title",
                                               "-metric", "-highlight-color", "-ping")]


def _сбой_либы(прог, e, имя="-"):
    """Исключение microimg → текст ImageMagick. None — не беда либы."""
    mi = _mi()
    if not isinstance(e, getattr(mi, "ImageError", ())):
        return None
    if isinstance(e, getattr(mi, "LimitExceededError", ())):
        return "%s: cache resources exhausted `%s' @ error/cache.c/OpenPixelCache/4119.\n" % (
            ПРЕФИКС[прог], имя)
    return "%s: improper image header `%s' @ %s.\n" % (ПРЕФИКС[прог], имя, ГДЕ["header"])


def _версия(прог):
    return ("%s\nCopyright: (C) 1999 ImageMagick Studio LLC\nLicense: "
            "https://imagemagick.org/script/license.php\nFeatures: Cipher DPC Modules OpenMP(4.5) \n"
            "Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 jpeg "
            "lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml zlib\n" % ВЕРСИЯ_IM)


# ═════════════════════════ convert ═════════════════════════

@command(
    "convert",
    description="Convert between image formats and resize, crop, rotate, draw on, blur and combine images (ImageMagick).",
    differences=[
        "writes PNG, JPEG and GIF; also txt: (pixel list) and info:",
        "-trim keeps no virtual canvas offset: the page is always +0+0",
        "-filter: Point, Box, Triangle",
        "-font: Sans, Serif and .ttf/.otf files",
        "-convolve takes a 3x3 kernel",
    ],
    result_codes=(0,),
    flags=_флаги(ОБЩИЕ_ОПЦИИ),
)
class Convert(_Файлы):
    @main
    async def run(self, ctx, *words, **флаги):
        прог = "convert"
        слова = _слова(ctx)
        if any(с[0] == "opt" and с[1] == "-version" for с in слова):
            ctx.write(_версия(прог))
            return 0
        if not слова:
            ctx.write(_версия(прог) + "Usage: convert-im6.q16 [options ...] file [ [options ...] "
                      "file ...] [options ...] file\n")
            ctx.write_error("%s: missing required argument  @ error/convert.c/ConvertImageCommand/545.\n"
                            % ПРЕФИКС[прог])
            return 1
        места = [i for i, с in enumerate(слова) if с[0] == "word" and с[1] not in ПЛЮС]
        if len(места) < 2:
            последнее = слова[-1][1] if слова[-1][0] == "word" else (слова[-1][2] or слова[-1][1])
            ctx.write_error("%s:  `%s' @ %s.\n" % (ПРЕФИКС[прог], последнее, ГДЕ["missing"]))
            return 1
        выход_i = места[-1]
        выход = слова[выход_i][1]
        имена = [_файл_из_слова(с[1]) for i, с in enumerate(слова)
                 if с[0] == "word" and i != выход_i and с[1] not in ПЛЮС]
        имена += [с[2] for с in слова if с[0] == "opt" and с[1] == "-font" and с[2]
                  and с[2].lower().endswith(РАСШИРЕНИЯ_ШРИФТОВ)]
        прочитано = await _прочитать_всё(ctx, имена)
        машина = Машина(прог, _шрифты(прог, слова, прочитано))
        взять = _данные(прог, прочитано, ctx)
        ошибки = []
        try:
            остаток = слова[:выход_i] + слова[выход_i + 1:]
            i = 0
            while i < len(остаток):
                с = остаток[i]
                try:
                    if с[0] == "word" and с[1] not in ПЛЮС:
                        машина.добавить(с[1], взять)
                        i += 1
                        continue
                    if с[0] == "opt" and с[1] == "-write":
                        # Неудача -write у IM — ошибка и работа дальше; код выхода 1.
                        try:
                            await _записать_картинки(ctx, прог, с[2], машина.список, машина.н)
                        except Отказ as о:
                            ошибки.append(о.текст)
                        i += 1
                        continue
                    конец = i + 1
                    if с[0] == "opt" and с[1] in ("-annotate", "-limit") and конец < len(остаток) \
                            and остаток[конец][0] == "word":
                        конец += 1
                    if с[0] == "word" and с[1] in ("+profile", "+set") and конец < len(остаток):
                        конец += 1
                    _исполнить(машина, остаток, взять, i, конец)
                    i = конец
                except Отказ as о:
                    if с[0] == "word":
                        ошибки.append(о.текст)
                        i += 1
                        continue
                    raise
                except Exception as e:
                    текст = _сбой_либы(прог, e, машина.текущее) if с[0] == "word" else None
                    if текст is None:
                        raise
                    ошибки.append(текст)
                    i += 1
                    continue
            if not машина.список:
                ctx.write_error("".join(ошибки) + _ошибка(прог, "no images defined", выход, ГДЕ["noimages"]))
                return 1
            await _записать_картинки(ctx, прог, выход, машина.список, машина.н)
        except Отказ as о:
            ctx.write_error("".join(ошибки) + о.текст)
            return о.код
        except Exception as e:
            текст = _сбой_либы(прог, e, машина.текущее or выход)
            if текст is None:
                raise
            ctx.write_error("".join(ошибки) + текст)
            return 1
        if ошибки:
            ctx.write_error("".join(ошибки))
            return 1
        return 0


# ═════════════════════════ identify ═════════════════════════

def _размер_файла(n):
    """Как печатает identify: байты до мебибайта, дальше — MiB/GiB с шестью знаками."""
    if n < 1 << 20:
        return "%dB" % n
    if n < 1 << 30:
        return "%sMiB" % ("%.6g" % (n / float(1 << 20)))
    return "%sGiB" % ("%.6g" % (n / float(1 << 30)))


def _сведения(прог, имя, данные, кадры_выбор=None, только_заголовок=False):
    """Байты → [(кадр-или-None, мета)] и общие сведения для identify."""
    mi = _mi()
    вид = _сигнатура(данные, имя)
    if вид is None:
        декодировать(прог, имя, данные)            # бросит тот же отказ, что convert
    детали = {}
    try:
        осмотр = mi.inspect(данные, fulldecode=False)
        детали = dict(осмотр) if осмотр else {}
    except Exception:
        pass
    try:
        кадры = декодировать(прог, имя, данные, кадры_выбор)
    except Отказ as о:
        # identify без -verbose у IM читает только заголовок (ping): огромная картинка
        # называет свои размеры, а не выгорает. Пиксели здесь не нужны.
        if not только_заголовок or "cache resources exhausted" not in о.текст:
            raise
        try:
            мета = mi.probe(данные)
        except Exception:
            raise о
        кадры = [(_Заголовок(ф), вид) for ф in мета.frame_metas]
        if кадры_выбор is not None:
            кадры = [кадры[i] for i in кадры_выбор if 0 <= i < len(кадры)] or None
            if кадры is None:
                raise Отказ(_ошибка(прог, "no images defined", имя, ГДЕ["noimages"]))
    return вид, детали, кадры


class _Заголовок:
    """Кадр без пикселей — только то, что сказал заголовок файла (ping)."""

    def __init__(self, мета):
        self.width, self.height, self.pixel_format = мета.width, мета.height, мета.pixel_format
        self.data = None


def _цвета_палитры(кадр):
    """Число цветов кадра — для `Nc` у палитровых картинок (до 256)."""
    if кадр.data is None:
        return None
    данные = bytes(кадр.data)
    шаг = {"bgr8": 3, "bgra8": 4, "gray8": 1}.get(кадр.pixel_format)
    if not шаг:
        return None
    # Перебор на уровне C: срезы с шагом и zip, без цикла Python по пикселям.
    цвета = set(zip(*(данные[k::шаг] for k in range(шаг))))
    return len(цвета) if len(цвета) <= 256 else None


def _строка_identify(имя, индекс, всего, вид, детали, кадр, размер_файла, последний):
    формат = ИМЯ_ФОРМАТА.get(вид, (вид or "").upper())
    глубина = 16 if кадр.pixel_format.endswith("16") else 8
    серый = кадр.pixel_format.startswith("gray")
    цвет_вид = детали.get("color_kind") or ""
    часть = []
    if серый:
        часть.append("Grayscale Gray" if вид != "jpeg" else "Gray")
        часть.append("%dc" % (1 << (детали.get("bit_depth") or глубина)) if вид != "jpeg" else "256c")
    else:
        часть.append("sRGB")
        if вид == "gif" or "pal" in цвет_вид or "index" in цвет_вид:
            n = _цвета_палитры(кадр)
            if n:
                часть.append("%dc" % max(2, n))
    метка = "%s[%d]" % (имя, индекс) if всего > 1 else имя
    хвост = (" " + _размер_файла(размер_файла)) if последний else ""
    return "%s %s %dx%d %dx%d+0+0 %d-bit %s%s 0.000u 0:00.000" % (
        метка, формат, кадр.width, кадр.height, кадр.width, кадр.height, глубина,
        " ".join(часть), хвост)


def _формат_identify(шаблон, имя, вид, детали, кадр, размер_файла, всего, индекс):
    """`-format` с экранированием ImageMagick: %w %h %m %f %d %e %t %b %z %n %k %[...]."""
    import posixpath as pp
    серый = кадр.pixel_format.startswith("gray")
    замены = {
        "w": str(кадр.width), "h": str(кадр.height),
        "W": str(кадр.width), "H": str(кадр.height),
        "m": ИМЯ_ФОРМАТА.get(вид, (вид or "").upper()), "f": pp.basename(имя),
        "d": pp.dirname(имя), "e": pp.splitext(имя)[1][1:], "t": pp.splitext(pp.basename(имя))[0],
        "i": имя, "b": _размер_файла(размер_файла), "z": "16" if кадр.pixel_format.endswith("16") else "8",
        "n": str(всего), "s": str(индекс), "p": str(индекс), "x": "72", "y": "72",
        "r": ("PseudoClass Gray" if серый else "DirectClass sRGB"), "%": "%",
        "k": str(_цвета_палитры(кадр) or 0),
    }
    свойства = {"colorspace": "Gray" if серый else "sRGB", "type": "Grayscale" if серый else "TrueColor",
                "width": str(кадр.width), "height": str(кадр.height),
                "fx:w": str(кадр.width), "fx:h": str(кадр.height),
                "magick": замены["m"], "filename": замены["f"], "size": замены["b"],
                "orientation": ОРИЕНТАЦИЯ_IM.get(_ориентация(кадр), "Undefined")}
    итог = []
    i = 0
    while i < len(шаблон):
        с = шаблон[i]
        if с == "\\" and i + 1 < len(шаблон):
            итог.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(шаблон[i + 1], шаблон[i + 1]))
            i += 2
            continue
        if с == "%" and i + 1 < len(шаблон):
            след = шаблон[i + 1]
            if след == "[":
                конец = шаблон.find("]", i)
                if конец > 0:
                    итог.append(свойства.get(шаблон[i + 2:конец].strip().lower(), ""))
                    i = конец + 1
                    continue
            итог.append(замены.get(след, "%" + след))
            i += 2
            continue
        итог.append(с)
        i += 1
    return "".join(итог)


@command(
    "identify",
    description="Describe the format and characteristics of image files (ImageMagick).",
    differences=["-verbose shows format, geometry, depth, colorspace and channel statistics"],
    result_codes=(0,),
    flags=_флаги(["-format", "-ping", "-verbose", "-quiet", "-define", "-density"]),
)
class Identify(_Файлы):
    @main
    async def run(self, ctx, *words, **флаги):
        прог = "identify"
        слова = _слова(ctx)
        шаблон = next((с[2] for с in слова if с[0] == "opt" and с[1] == "-format"), None)
        подробно = any(с[0] == "opt" and с[1] == "-verbose" for с in слова)
        входы = [с[1] for с in слова if с[0] == "word"]
        if not входы:
            ctx.write(_версия(прог))
            ctx.write_error("%s: missing an image filename  @ error/identify.c/IdentifyImageCommand/1008.\n"
                            % ПРЕФИКС[прог])
            return 1
        прочитано = await _прочитать_всё(ctx, [_файл_из_слова(в) for в in входы])
        взять = _данные(прог, прочитано, ctx)
        вывод, ошибки = [], []
        код = 0
        for вход in входы:
            мк = re.match(r"^(.*)\[(\d+)(?:-(\d+))?\]$", вход)
            файл = _файл_из_слова(вход) or "-"
            выбор = list(range(int(мк.group(2)), int(мк.group(3) or мк.group(2)) + 1)) if мк else None
            try:
                данные = взять(файл)
                вид, детали, кадры = _сведения(прог, файл, данные, выбор, только_заголовок=not подробно)
            except Отказ as о:
                ошибки.append(о.текст)
                код = 1
                continue
            except Exception as e:
                текст = _сбой_либы(прог, e, файл)
                if текст is None:
                    raise
                ошибки.append(текст)
                код = 1
                continue
            имя = вход if файл != "-" else "-=>/tmp/magick-k3P9xQ2vLmR7tYwZ8nB4cD6fH1jS5gA"
            for i, (кадр, _) in enumerate(кадры):
                if шаблон is not None:
                    вывод.append(_формат_identify(шаблон, файл, вид, детали, кадр, len(данные),
                                                  len(кадры), i))
                elif подробно:
                    вывод.append(_подробно(файл, вид, детали, кадр, len(данные)))
                else:
                    вывод.append(_строка_identify(имя, i, len(кадры), вид, детали, кадр,
                                                  len(данные), i == len(кадры) - 1) + "\n")
        ctx.write("".join(вывод))
        if ошибки:
            ctx.write_error("".join(ошибки))
        return код


def _подробно(имя, вид, детали, кадр, размер_файла):
    mi = _mi()
    формат = ИМЯ_ФОРМАТА.get(вид, (вид or "").upper())
    полное = {"JPEG": "JPEG (Joint Photographic Experts Group JFIF format)",
              "PNG": "PNG (Portable Network Graphics)", "GIF": "GIF (CompuServe graphics interchange format)",
              "BMP": "BMP (Microsoft Windows bitmap image)", "SVG": "SVG (Scalable Vector Graphics)",
              "TIFF": "TIFF (Tagged Image File Format)"}.get(формат, формат)
    серый = кадр.pixel_format.startswith("gray")
    альфа = кадр.pixel_format.endswith("a8") or кадр.pixel_format.endswith("a16")
    глубина = 16 if кадр.pixel_format.endswith("16") else 8
    каналы = ["gray"] if серый else (["red", "green", "blue"] + (["alpha"] if альфа else []))
    крайние = mi.channel_stats(кадр)
    суммы = mi.channel_sums(кадр)
    пикселей = кадр.width * кадр.height
    ключи = {"red": "r", "green": "g", "blue": "b", "alpha": "a", "gray": "gray"}
    максимум = 65535.0 if глубина == 16 else 255.0
    строки = ["Image:", "  Filename: %s" % имя, "  Format: %s" % полное,
              "  Mime type: image/%s" % формат.lower(),
              "  Class: %s" % ("PseudoClass" if серый else "DirectClass"),
              "  Geometry: %dx%d+0+0" % (кадр.width, кадр.height), "  Units: Undefined",
              "  Colorspace: %s" % ("Gray" if серый else "sRGB"),
              "  Type: %s" % ("Grayscale" if серый else ("TrueColorAlpha" if альфа else "TrueColor")),
              "  Endianness: Undefined", "  Depth: %d-bit" % глубина, "  Channel depth:"]
    for к in каналы:
        строки.append("    %s: %d-bit" % (к.capitalize() if серый else к, глубина))
    строки += ["  Channel statistics:", "    Pixels: %d" % пикселей]
    порядок_сумм = list(getattr(суммы, "channels", ()) or ())
    for n, к in enumerate(каналы):
        мин, макс = крайние.get(ключи[к], (0, 0))
        сумма = 0.0
        if порядок_сумм:
            индекс = {"blue": 0, "green": 1, "red": 2, "alpha": 3, "gray": 0}[к]
            if индекс < len(порядок_сумм):
                сумма = порядок_сумм[индекс]
        среднее = сумма / пикселей if пикселей else 0.0
        строки += ["    %s:" % к.capitalize(),
                   "      min: %d  (%.6g)" % (мин, мин / максимум),
                   "      max: %d (%.6g)" % (макс, макс / максимум),
                   "      mean: %.6g (%.6g)" % (среднее, среднее / максимум)]
    # Размеры — как файл записан (как IM); пометка «как держали камеру» — отдельной строкой.
    строки += ["  Orientation: %s" % ОРИЕНТАЦИЯ_IM.get(_ориентация(кадр), "Undefined"),
               "  Filesize: %s" % _размер_файла(размер_файла),
               "  Number pixels: %d" % пикселей, ""]
    return "\n".join(строки)


# ═════════════════════════ compare ═════════════════════════

@command(
    "compare",
    description="Compare two images: a metric of how much they differ, and a picture of the differences (ImageMagick).",
    differences=["-metric: AE, RMSE, PSNR, MAE, MSE"],
    result_codes=(0, 1),
    flags=_флаги(["-metric", "-fuzz", "-highlight-color", "-compose", "-quiet", "-define"]),
)
class Compare(_Файлы):
    @main
    async def run(self, ctx, *words, **флаги):
        прог = "compare"
        слова = _слова(ctx)
        метрика = next((с[2] for с in слова if с[0] == "opt" and с[1] == "-metric"), None)
        допуск = 0.0
        подсветка = "red"
        for с in слова:
            if с[0] == "opt" and с[1] == "-fuzz":
                допуск = float(с[2].rstrip("%")) / 100.0 if с[2].endswith("%") else float(с[2]) / 65535.0
            if с[0] == "opt" and с[1] == "-highlight-color":
                подсветка = с[2]
        входы = [с[1] for с in слова if с[0] == "word"]
        if len(входы) < 2:
            ctx.write_error("%s: missing an image filename `%s' @ error/compare.c/CompareImagesCommand/1033.\n"
                            % (ПРЕФИКС[прог], входы[-1] if входы else ""))
            return 2
        a_имя, b_имя = входы[0], входы[1]
        выход = входы[2] if len(входы) > 2 else None
        прочитано = await _прочитать_всё(ctx, [_файл_из_слова(a_имя), _файл_из_слова(b_имя)])
        взять = _данные(прог, прочитано, ctx)
        try:
            a = декодировать(прог, a_имя, взять(_файл_из_слова(a_имя) or "-"))[0][0]
            b = декодировать(прог, b_имя, взять(_файл_из_слова(b_имя) or "-"))[0][0]
            if _автоповорот():
                a, b = _выпрямить(a, _ориентация(a)), _выпрямить(b, _ориентация(b))
            значения, маска_кадр = _сравнить(a, b, допуск)
            if метрика:
                ctx.write_error(_метрика(метрика.upper(), значения, прог) )
            различны = значения["ae"] > 0
            if выход and выход.lower() not in ("null:", "null"):
                картинка = _картинка_разницы(a, маска_кадр, _цвет(подсветка, прог))
                await _записать_картинки(ctx, прог, выход, [Картинка(картинка, "png", выход)], {})
            return 1 if различны else 0
        except Отказ as о:
            ctx.write_error(о.текст)
            return 2
        except Exception as e:
            текст = _сбой_либы(прог, e, a_имя)
            if текст is None:
                raise
            ctx.write_error(текст)
            return 2


def _сравнить(a, b, допуск):
    """Метрики разницы. Разный размер — сравнение по большей площади, лишнее — несовпадение."""
    mi = _mi()
    import collections
    import math
    ш, в = max(a.width, b.width), max(a.height, b.height)

    def к_rgb(к):
        к = mi.convert(к, "bgr8") if к.pixel_format != "bgr8" else к
        if (к.width, к.height) == (ш, в):
            return к
        холст = mi.Canvas(ш, в, "bgr8")
        g = холст.graphics()
        g.fill((0, 0, 0))
        g.blit(mi.Canvas.from_frame(к), 0, 0)
        return холст.to_frame()
    ra, rb = к_rgb(a), к_rgb(b)
    разница = mi.difference(ra, rb)
    разница = разница.to_frame() if hasattr(разница, "to_frame") else разница
    байты = bytes(разница.data)
    порог = int(допуск * 255)
    # Пиксель различается, если хоть один канал отличается больше допуска.
    r, g_, b_ = байты[2::3], байты[1::3], байты[0::3]
    отличных = sum(1 for x, y, z in zip(r, g_, b_) if x > порог or y > порог or z > порог)
    if (a.width, a.height) != (b.width, b.height):
        отличных = max(отличных, ш * в)
    счёт = collections.Counter(байты)
    квадраты = sum(n * v * v for v, n in счёт.items())
    модули = sum(n * v for v, n in счёт.items())
    всего = len(байты) or 1
    mse = квадраты / всего / (255.0 * 255.0)
    mae = модули / всего / 255.0
    rmse = math.sqrt(mse)
    psnr = float("inf") if mse == 0 else 10.0 * math.log10(1.0 / mse)
    маска = mi.binarize(mi.convert(разница, "gray8"), threshold=max(1, порог + 1) / 255.0 if порог else 1 / 255.0)
    маска = маска.to_frame() if hasattr(маска, "to_frame") else маска
    return {"ae": отличных, "mse": mse, "mae": mae, "rmse": rmse, "psnr": psnr}, маска


def _метрика(имя, з, прог):
    if имя == "AE":
        return "%d" % з["ae"]
    if имя == "RMSE":
        return "%.6g (%.6g)" % (з["rmse"] * 65535.0, з["rmse"])
    if имя == "MSE":
        return "%.6g (%.6g)" % (з["mse"] * 65535.0, з["mse"])
    if имя == "MAE":
        return "%.6g (%.6g)" % (з["mae"] * 65535.0, з["mae"])
    if имя == "PSNR":
        if з["psnr"] == float("inf"):
            return "inf (inf)"
        return "%.6g (%.6g)" % (з["psnr"], з["psnr"] / 100.0)
    raise Отказ("%s: unrecognized metric type `%s' @ error/compare.c/CompareImagesCommand/1009.\n"
                % (ПРЕФИКС[прог], имя), 2)


def _картинка_разницы(a, маска, подсветка):
    """Как у compare: исходник бледно, отличия — цветом подсветки."""
    mi = _mi()
    фон = mi.convert(a, "bgr8") if a.pixel_format != "bgr8" else a
    фон = mi.levels(фон, out_black=0.8, out_white=1.0)
    фон = фон.to_frame() if hasattr(фон, "to_frame") else фон
    холст = mi.Canvas.from_frame(фон)
    красный = mi.Canvas(маска.width, маска.height, "bgr8")
    красный.graphics().fill(подсветка[:3])
    холст.graphics().alpha_blit(красный, 0, 0, mask=mi.Canvas.from_frame(маска))
    return холст.to_frame()


# ═════════════════════════ composite ═════════════════════════

@command(
    "composite",
    description="Overlay one image on another: watermark, logo in a corner, masked blend (ImageMagick).",
    differences=["writes PNG, JPEG and GIF"],
    result_codes=(0,),
    flags=[Flag("-tile", param="tile", description="Repeat the overlay across and down the image",
                repeatable=True)] + _флаги(
        ["-gravity", "-geometry", "-compose", "-dissolve", "-blend", "-watermark", "-quality",
         "-resize", "-quiet", "-define", "-strip", "-version", "-depth", "-write"]),
)
class Composite(_Файлы):
    @main
    async def run(self, ctx, *words, **флаги):
        прог = "composite"
        слова = _слова(ctx, булевы={"-tile"})
        if any(с[0] == "opt" and с[1] == "-version" for с in слова):
            ctx.write(_версия(прог))
            return 0
        входы = [с[1] for с in слова if с[0] == "word"]
        if len(входы) < 3:
            ctx.write(_версия(прог) + "Usage: composite-im6.q16 [options ...] image [options ...] composite\n"
                      "  [ [options ...] mask ] [options ...] composite\n")
            ctx.write_error("%s: missing required argument  @ error/composite.c/CompositeImageCommand/449.\n"
                            % ПРЕФИКС[прог])
            return 1
        выход = входы[-1]
        верх_слово, низ_слово = входы[0], входы[1]
        маска_слово = входы[2] if len(входы) > 3 else None
        прочитано = await _прочитать_всё(ctx, [_файл_из_слова(в) for в in входы[:-1]])
        машина = Машина(прог)
        мозаика = False
        for с in слова:
            if с[0] != "opt":
                continue
            if с[1] == "-tile":
                мозаика = True
            elif с[1] in ("-gravity", "-geometry", "-compose", "-dissolve", "-blend", "-watermark",
                          "-quality", "-define"):
                машина.настройка(с[1], с[2])
        взять = _данные(прог, прочитано, ctx)
        try:
            for слово in [низ_слово, верх_слово] + ([маска_слово] if маска_слово else []):
                машина.добавить(слово, взять)
        except Отказ as о:
            ctx.write_error(о.текст + "%s:  `%s' @ error/composite.c/CompositeImageCommand/1605.\n"
                            % (ПРЕФИКС[прог], выход))
            return 1
        try:
            низ, верх = машина.список[0], машина.список[1]
            if "-resize" in [с[1] for с in слова if с[0] == "opt"]:
                г = _геометрия(next(с[2] for с in слова if с[0] == "opt" and с[1] == "-resize"), прог)
                низ.кадр = машина.mi.resize(низ.кадр, *_размер_по_геометрии(низ.кадр.width, низ.кадр.height, г))
            маска = машина.список[2].кадр if маска_слово else None
            if мозаика:
                верх_кадр = _замостить(машина.mi, верх.кадр, низ.кадр.width, низ.кадр.height)
                машина.н["geometry"] = None
                машина.н["gravity"] = None
            else:
                верх_кадр = верх.кадр
            итог = Картинка(машина._наложить(низ.кадр, верх_кадр, маска), низ.формат, низ.имя,
                            байт=низ.байт, серая=низ.серая and верх.серая)
            for с in слова:
                if с[0] == "opt" and с[1] == "-write":
                    await _записать_картинки(ctx, прог, с[2], [итог], машина.н)
            await _записать_картинки(ctx, прог, выход, [итог], машина.н)
        except Отказ as о:
            ctx.write_error(о.текст)
            return о.код
        except Exception as e:
            текст = _сбой_либы(прог, e, низ_слово)
            if текст is None:
                raise
            ctx.write_error(текст)
            return 1
        return 0


def _замостить(mi, кадр, ш, в):
    """`composite -tile`: накладываемая картинка повторена на весь низ."""
    холст = mi.Canvas(ш, в, "bgra8")
    g = холст.graphics()
    плитка = mi.Canvas.from_frame(_в_bgra(кадр))
    for y in range(0, в, кадр.height):
        for x in range(0, ш, кадр.width):
            g.alpha_blit(плитка, x, y)
    return холст.to_frame()


# ═════════════════════════ apngasm ═════════════════════════

СПРАВКА_APNGASM = (
    "\n%s\n\n"
    "Usage   : apngasm output.png frame001.png [options]\n"
    "          apngasm output.png frame*.png   [options]\n\n"
    "Options :\n"
    "1 10    : frame delay is 1/10 sec. (default)\n"
    "-l2     : 2 loops (default is 0, forever)\n"
    "-f      : skip the first frame\n"
    "-hs##   : input is horizontal strip of ## frames (example: -hs12)\n"
    "-vs##   : input is vertical strip of ## frames   (example: -vs12)\n"
    "-kp     : keep palette\n"
    "-kc     : keep color type\n"
    "-z0     : zlib compression\n"
    "-z1     : 7zip compression (default)\n"
    "-z2     : Zopfli compression\n"
    "-i##    : number of iterations (default -i15)\n" % ВЕРСИЯ_APNGASM)


def _имя_последовательности(имя):
    """`frames/f01.png` → ("frames/f", "01", ".png"). Номер — цифры перед расширением."""
    папка, файл = posixpath.split(имя)
    точка = файл.rfind(".")
    основа, расш = (файл[:точка], файл[точка:]) if точка > 0 else (файл, "")
    м = re.search(r"(\d*)$", основа)
    return posixpath.join(папка, основа[:м.start()]), м.group(1), расш


def _задержка_из_txt(данные):
    """`delay=3/10` (файл кадра .txt у apngasm) → (3, 10) или None."""
    м = re.search(rb"delay\s*=\s*(\d+)\s*/\s*(\d+)", данные or b"")
    if м and int(м.group(2)):
        return int(м.group(1)), int(м.group(2))
    return None


@command(
    "apngasm",
    description="Assemble an animated PNG (APNG) from numbered PNG frames: "
                "apngasm out.png frame01.png [delay_num delay_den] [-l loops].",
    differences=["-f leaves the first frame out of the file"],
    result_codes=(0,),
    flags=[
        Flag("-l", param="loops", takes_value=True, description="Number of loops, 0 = forever: -l2"),
        Flag("-f", param="skip_first", description="Skip the first frame"),
        # Опции apngasm склеены со значением: -hs12, -vs12, -kp, -kc. Склейку движок даёт
        # только однобуквенным флагам — значит, как у getopt: -h/-v/-k с хвостом s12, p, c.
        Flag("-h", param="h_tail", takes_value=True, description="Input is a horizontal strip of N frames: -hs12"),
        Flag("-v", param="v_tail", takes_value=True, description="Input is a vertical strip of N frames: -vs12"),
        Flag("-k", param="k_tail", takes_value=True, repeatable=True,
             description="Keep the palette (-kp) or the color type (-kc)"),
        Flag("-z", param="compression", takes_value=True, description="Compression: -z0 zlib, -z1 7zip, -z2 Zopfli"),
        Flag("-i", param="iterations", takes_value=True, description="Number of iterations: -i15"),
    ],
)
class Apngasm(_Файлы):
    @main
    async def run(self, ctx, *words, loops=None, skip_first=False, h_tail=None, v_tail=None,
                  k_tail=None, compression=None, iterations=None):
        mi = _mi()
        вывод = []
        hstrip = h_tail[1:] if h_tail and h_tail.startswith("s") else None
        vstrip = v_tail[1:] if v_tail and v_tail.startswith("s") else None

        def готово(код):
            ctx.write("".join(вывод))
            return код
        слова = [с.text for с in ctx.written if с.kind == "plain"]
        if len(слова) < 2:
            вывод.append(СПРАВКА_APNGASM)
            return готово(1)
        выход, первый = слова[0], слова[1]
        числа = [int(с) for с in слова[2:] if с.isdigit()]
        числитель, знаменатель = (числа + [1, 10][len(числа):])[:2] if числа else (1, 10)
        if len(числа) == 1:
            числитель, знаменатель = числа[0], 10
        сжатие = int(compression) if compression and compression.isdigit() else 1
        проходы = int(iterations) if iterations and iterations.isdigit() else 15
        повторы = int(loops) if loops and loops.isdigit() else 0
        способ = {0: "ZLIB"}.get(сжатие) or ("%s with %d iterations"
                                             % ("ZOPFLI" if сжатие == 2 else "7ZIP", проходы))
        вывод.append("\n%s using %s\n\n" % (ВЕРСИЯ_APNGASM, способ))
        сведения = await ctx.channel.call("info", [первый])
        if not сведения[0] or сведения[0].get("directory"):
            вывод.append("Error: can't open the file '%s'" % первый)
            return готово(1)
        кадры, задержки = [], []
        полоса = hstrip or vstrip
        if полоса:
            вывод.append("loading %s\n" % первый)
            данные = (await ctx.channel.call("read", [первый]))[0].get("bytes")
            картинка = _png_кадр(mi, данные)
            if картинка is None:
                вывод.append("Error: can't load '%s'\n" % первый)
                return готово(1)
            n = max(1, int(полоса) if str(полоса).isdigit() else 1)
            ш, в = картинка.width, картинка.height
            if hstrip:
                шк = ш // n
                кадры = [mi.crop(картинка, (i * шк, 0, шк, в)) for i in range(n)] if шк else [картинка]
            else:
                вк = в // n
                кадры = [mi.crop(картинка, (0, i * вк, ш, вк)) for i in range(n)] if вк else [картинка]
            задержки = [(числитель, знаменатель)] * len(кадры)
            начало = 0 if skip_first else 1
            всего = len(кадры) - (1 if skip_first else 0)
        else:
            основа, цифры, расш = _имя_последовательности(первый)
            номер = int(цифры) if цифры else 0
            ширина = len(цифры)

            def имя_номер(k):
                return "%s%s%s" % (основа, str(k).zfill(ширина), расш)
            имена = []
            while True:
                пачка = [имя_номер(номер + len(имена) + j) for j in range(32)]
                есть = await ctx.channel.call("info", пачка)
                for имя, св in zip(пачка, есть):
                    if not св or св.get("directory"):
                        break
                    имена.append(имя)
                else:
                    continue
                break
            if not имена:
                имена = [имя_номер(номер)]
            начало = 0 if skip_first else 1
            всего = len(имена) - (1 if skip_first else 0)
            txt = [основа + str(номер + k).zfill(ширина) + ".txt" for k in range(len(имена))]
            ответы = await ctx.channel.call("read", имена + txt)
            for k, имя in enumerate(имена):
                вывод.append("loading %s (%d of %d)\n" % (имя, k + начало, всего))
                кадр = _png_кадр(mi, ответы[k].get("bytes"))
                if кадр is None:
                    вывод.append("Error: can't load '%s'\n" % имя)
                    return готово(1)
                if кадры and (кадр.width, кадр.height) != (кадры[0].width, кадры[0].height):
                    вывод.append("Error at %s: different image size\n" % txt[k])
                    return готово(1)
                кадры.append(кадр)
                задержки.append(_задержка_из_txt(ответы[len(имена) + k].get("bytes"))
                                or (числитель, знаменатель))
        for k in range(len(кадры)):
            вывод.append("saving %s (frame %d of %d)\n" % (выход, k + начало, всего))
        if skip_first and len(кадры) > 1:
            кадры, задержки = кадры[1:], задержки[1:]
        готовые = [mi.make_frame(к.width, к.height, к.pixel_format, к.data,
                                 duration_ms=max(1, round(1000 * ч / з)))
                   for к, (ч, з) in zip(кадры, задержки)]
        анимация = mi.build_animation(готовые, loop_count=повторы)
        беда = (await ctx.channel.call("write", [{"path": выход, "bytes": bytes(mi.encode_png(анимация))}]))[0]
        if беда:
            вывод.append("Error: can't save to file '%s'\n" % выход)
            return готово(1)
        вывод.append("all done\n")
        return готово(0)


def _png_кадр(mi, данные):
    """Байты PNG → первый кадр; не PNG или битый — None (apngasm читает только PNG)."""
    if not данные or bytes(данные[:8]) != b"\x89PNG\r\n\x1a\n":
        return None
    try:
        return mi.decode(bytes(данные)).frames[0]
    except Exception:
        return None


# ═════════════════════════ apngdis ═════════════════════════

@command(
    "apngdis",
    description="Split an animated PNG (APNG) into frames: apngdis anim.png [name] writes "
                "apngframe1.png, apngframe1.txt (delay) ... next to the file.",
    result_codes=(0,),
    flags=[],
)
class Apngdis(_Файлы):
    @main
    async def run(self, ctx, *words):
        mi = _mi()
        слова = [с.text for с in ctx.written if с.kind == "plain"]
        вывод = ["\n%s\n\n" % ВЕРСИЯ_APNGDIS]
        if not слова:
            вывод.append("Usage: apngdis anim.png [name]\n")
            ctx.write("".join(вывод))
            return 1
        вход = слова[0]
        приставка = слова[1] if len(слова) > 1 else "apngframe"
        вывод.append("Reading '%s'...\n" % вход)
        ответ = (await ctx.channel.call("read", [вход]))[0]
        данные = ответ.get("bytes")
        кадры = None
        if данные and bytes(данные[:8]) == b"\x89PNG\r\n\x1a\n":
            try:
                кадры = list(mi.decode(bytes(данные)).frames)
            except Exception:
                кадры = None
        if not кадры:
            вывод.append("load_apng() failed: '%s'\n" % вход)
            ctx.write("".join(вывод))
            return 1
        папка = posixpath.dirname(вход)
        ширина = len(str(len(кадры)))
        задания = []
        for i, кадр in enumerate(кадры, 1):
            вывод.append("extracting frame %d of %d\n" % (i, len(кадры)))
            основа = posixpath.join(папка, "%s%s" % (приставка, str(i).zfill(ширина)))
            мс = кадр.duration_ms if (кадр.duration_ms or 0) > 0 else 100
            доля = _дробь(мс)
            задания.append({"path": основа + ".png", "bytes": bytes(mi.encode_png(кадр))})
            задания.append({"path": основа + ".txt", "bytes": ("delay=%d/%d\n" % доля).encode()})
        беды = await ctx.channel.call("write", задания)
        if any(беды):
            вывод.append("Error: can't save '%s'\n" % next(з["path"] for з, б in zip(задания, беды) if б))
            ctx.write("".join(вывод))
            return 1
        вывод.append("all done\n")
        ctx.write("".join(вывод))
        return 0


def _дробь(мс):
    """Задержка в мс → дробь секунды, как её пишет apngasm: 100 → 1/10, 250 → 1/4."""
    from fractions import Fraction
    д = Fraction(int(мс), 1000)
    return д.numerator, д.denominator


# ═════════════════════════ jp2a ═════════════════════════

ПАЛИТРА_JP2A = "   ...',;:clodxkO0KXNWM"
СПРАВКА_JP2A = ("\n" + ВЕРСИЯ_JP2A + "\nUsage: jp2a [ options ] [ file(s) | URL(s) ]\n\n"
                "Convert files or URLs from JPEG/PNG format to ASCII.\n")


@command(
    "jp2a",
    description="Draw a JPEG or PNG picture as text characters (ASCII art): jp2a --width=80 photo.jpg.",
    differences=["the scaler is its own: the same picture, other characters here and there"],
    result_codes=(0,),
    flags=[
        Flag("--width", param="width", takes_value=True, description="Output width; height follows the aspect ratio"),
        Flag("--height", param="height", takes_value=True, description="Output height; width follows the aspect ratio"),
        Flag("--size", param="size", takes_value=True, description="Output width and height: --size=80x25"),
        Flag("-i", "--invert", param="invert", description="Invert: for a light background"),
        Flag("--background", param="background", takes_value=True, description="dark (default) or light"),
        Flag("--chars", param="chars", takes_value=True, description="Characters from black to white"),
        Flag("-b", "--border", param="border", description="Draw a border around the picture"),
        Flag("-x", "--flipx", param="flipx", description="Flip left to right"),
        Flag("-y", "--flipy", param="flipy", description="Flip upside down"),
        Flag("--output", param="output", takes_value=True, description="Write to this file"),
        Flag("-V", "--version", param="version", description="Print the version"),
    ],
)
class Jp2a(_Файлы):
    @main
    async def run(self, ctx, *words, width=None, height=None, size=None, invert=False,
                  background=None, chars=None, border=False, flipx=False, flipy=False,
                  output=None, version=False):
        mi = _mi()
        if version:
            ctx.write(ВЕРСИЯ_JP2A)
            return 0
        for имя, значение in (("--width", width), ("--height", height)):
            if значение is not None and not str(значение).isdigit():
                ctx.write_error("Unknown option %s=%s\n" % (имя, значение) + СПРАВКА_JP2A)
                return 1
        if size is not None and not re.fullmatch(r"\d+x\d+", size):
            ctx.write_error("Unknown option --size=%s\n" % size + СПРАВКА_JP2A)
            return 1
        палитра = ПАЛИТРА_JP2A if chars is None else chars
        if len(палитра) < 2:
            ctx.write_error("You must specify at least two characters in --chars.\n")
            return 1
        светлый = bool(invert) or (background or "").lower() == "light"
        файлы = [с.text for с in ctx.written if с.kind == "plain"]
        if not файлы:
            ctx.write_error("No files specified.\n" + СПРАВКА_JP2A)
            return 1
        прочитано = await _прочитать_всё(ctx, [ф for ф in файлы if ф != "-"])
        текст, ошибки, код = [], [], 0
        for ф in файлы:
            данные = ctx.data if ф == "-" else прочитано.get(ф)
            if данные is None or isinstance(данные, tuple):
                ошибки.append("Can't open %s\n" % ф)
                код = 1
                continue
            данные = bytes(данные)
            if not (данные[:3] == b"\xff\xd8\xff" or данные[:8] == b"\x89PNG\r\n\x1a\n"):
                голова = (данные + b"\0\0")[:2]
                ошибки.append("Not a JPEG file: starts with 0x%02x 0x%02x\nNot a PNG file: Wrong signature\n"
                              % (голова[0], голова[1]))
                код = 1
                continue
            кадр = mi.decode(данные).frames[0]
            if _автоповорот():
                кадр = _выпрямить(кадр, _ориентация(кадр))
            ш, в = _размер_jp2a(кадр.width, кадр.height, width, height, size)
            if ш < 1 or в < 1:
                continue
            кадр = mi.resize(кадр, ш, в, method="area")
            if flipx:
                кадр = mi.flip_h(кадр)
            if flipy:
                кадр = mi.flip_v(кадр)
            # to_ascii: тёмное — к концу палитры, если не invert. У jp2a чёрное — ЛЕВЫЙ символ,
            # поэтому по умолчанию invert=True; светлый фон — наоборот.
            рисунок = mi.to_ascii(кадр, cols=ш, aspect=False, ramp=палитра, invert=not светлый)
            строки = рисунок.split("\n")[:в]
            if border:
                строки = ["+" + "-" * ш + "+"] + ["|" + с + "|" for с in строки] + ["+" + "-" * ш + "+"]
            текст.append("\n".join(строки) + "\n")
        итог = "".join(текст)
        if output is not None:
            беда = (await ctx.channel.call("write", [{"path": output, "bytes": итог.encode()}]))[0]
            if беда:
                ошибки.append("Could not open '%s' for writing.\n" % output)
                код = 1
        else:
            ctx.write(итог)
        if ошибки:
            ctx.write_error("".join(ошибки))
        return код


def _размер_jp2a(ш, в, ширина, высота, размер):
    """Размер в символах, как у jp2a: символ вдвое выше своей ширины; без размера — вписать
    в 80×23 (терминала у оболочки нет, jp2a тогда берёт 80×24 без последней строки)."""
    if размер:
        a, b = размер.split("x")
        return int(a), int(b)
    if (ширина is not None and int(ширина) == 0) or (высота is not None and int(высота) == 0):
        return 0, 0                                   # как у jp2a: пустой вывод, без ошибки
    if ширина and int(ширина) > 0 and высота and int(высота) > 0:
        return int(ширина), int(высота)
    if ширина and int(ширина) > 0:
        return int(ширина), max(1, int(int(ширина) * в / ш / 2 + 0.5))
    if высота and int(высота) > 0:
        return max(1, int(int(высота) * 2 * ш / в + 0.5)), int(высота)
    по_высоте = int(23 * 2 * ш / в + 0.5)
    if по_высоте <= 80:
        return max(1, по_высоте), 23
    return 80, max(1, int(80 * в / ш / 2 + 0.5))


# ═════════════════════════ montage ═════════════════════════

@command(
    "montage",
    description="Put several images side by side in a grid, with optional labels (ImageMagick).",
    differences=["writes PNG, JPEG and GIF"],
    result_codes=(0,),
    flags=_флаги(["-tile", "-geometry", "-background", "-label", "-title", "-pointsize",
                  "-font", "-fill", "-quality", "-resize", "-border", "-bordercolor",
                  "-quiet", "-define", "-strip", "-gravity"]),
)
class Montage(_Файлы):
    @main
    async def run(self, ctx, *words, **флаги):
        прог = "montage"
        слова = _слова(ctx)
        входы = [с[1] for с in слова if с[0] == "word"]
        if len(входы) < 2:
            ctx.write_error("%s: missing an image filename `%s' @ error/montage.c/MontageImageCommand/1820.\n"
                            % (ПРЕФИКС[прог], входы[-1] if входы else ""))
            return 1
        выход = входы[-1]
        н = {с[1]: с[2] for с in слова if с[0] == "opt"}
        прочитано = await _прочитать_всё(ctx, [_файл_из_слова(в) for в in входы[:-1]])
        машина = Машина(прог)
        for с in слова:
            if с[0] == "opt" and с[1] in ("-background", "-fill", "-pointsize", "-font", "-quality",
                                          "-bordercolor"):
                машина.настройка(с[1], с[2])
        взять = _данные(прог, прочитано, ctx)
        ошибки = []
        for в in входы[:-1]:
            try:
                машина.добавить(в, взять)
            except Отказ as о:
                ошибки.append(о.текст)
        if not машина.список:
            ctx.write_error("".join(ошибки) + _ошибка(прог, "no images defined", выход, ГДЕ["noimages"]))
            return 1
        try:
            лист = _лист(машина, н)
            await _записать_картинки(ctx, прог, выход, [Картинка(лист, "png", выход)], машина.н)
        except Отказ as о:
            ctx.write_error("".join(ошибки) + о.текст)
            return о.код
        if ошибки:
            ctx.write_error("".join(ошибки))
            return 1
        return 0


def _лист(машина, н):
    mi = машина.mi
    картинки = [к.кадр for к in машина.список]
    if "-resize" in н:
        г = _геометрия(н["-resize"], "montage")
        картинки = [mi.resize(к, *_размер_по_геометрии(к.width, к.height, г)) for к in картинки]
    г = _геометрия(н.get("-geometry") or "120x120+4+3", "montage")
    отступ_x, отступ_y = int(г["x"]), int(г["y"])
    if г["w"] or г["h"]:
        ячейка_ш = int(г["w"] or г["h"])
        ячейка_в = int(г["h"] or г["w"])
        подогнанные = []
        for к in картинки:
            ш, в = _размер_по_геометрии(к.width, к.height, {"w": ячейка_ш, "h": ячейка_в, "pct": False,
                                                             "flags": "", "x": 0, "y": 0, "has_xy": False})
            подогнанные.append(mi.resize(к, ш, в, method="area" if ш <= к.width else "bilinear")
                               if (ш, в) != (к.width, к.height) else к)
        картинки = подогнанные
    else:
        ячейка_ш = max(к.width for к in картинки)
        ячейка_в = max(к.height for к in картинки)
    n = len(картинки)
    столбцы, строки = 0, 0
    if н.get("-tile"):
        мт = re.match(r"^(\d*)x?(\d*)$", н["-tile"])
        столбцы = int(мт.group(1)) if мт and мт.group(1) else 0
        строки = int(мт.group(2)) if мт and мт.group(2) else 0
    if not столбцы:
        столбцы = min(n, 6) if not строки else -(-n // строки)
    строки = строки or -(-n // столбцы)
    кегль = машина._кегль()
    подпись = н.get("-label")
    # Полосы — как у montage IM 6.9 (замер: pointsize 12 → подпись 20, заголовок 40;
    # 20 → 30 и 60). Заголовок пишется вдвое крупнее подписи.
    высота_подписи = int(round(кегль * 1.25)) + 5 if подпись else 0
    клетка_ш = ячейка_ш + 2 * отступ_x
    клетка_в = ячейка_в + 2 * отступ_y + высота_подписи
    заголовок = н.get("-title")
    высота_заголовка = int(round(кегль * 2.5)) + 10 if заголовок else 0
    фон = _цвет(машина.н["background"], "montage")
    холст = mi.Canvas(клетка_ш * столбцы, клетка_в * строки + высота_заголовка,
                      "bgra8" if фон[3] < 255 else "bgr8")
    g = холст.graphics()
    g.fill(фон)
    цвет = _цвет(машина.н["fill"], "montage")
    if заголовок:
        g.text(холст.width / 2, высота_заголовка / 2, заголовок, кегль * 2, цвет,
               h_align="center", v_align="middle", font=машина.шрифт())
    for i, к in enumerate(картинки):
        ст, сб = divmod(i, столбцы)
        x0 = сб * клетка_ш
        y0 = ст * клетка_в + высота_заголовка
        g.alpha_blit(mi.Canvas.from_frame(_в_bgra(к)), x0 + отступ_x + (ячейка_ш - к.width) // 2,
                     y0 + отступ_y + (ячейка_в - к.height) // 2)
        if подпись:
            текст = подпись.replace("%f", posixpath.basename(машина.список[i].имя)).replace(
                "%t", posixpath.splitext(posixpath.basename(машина.список[i].имя))[0]).replace(
                "%wx%h", "%dx%d" % (машина.список[i].кадр.width, машина.список[i].кадр.height))
            g.text(x0 + клетка_ш / 2, y0 + отступ_y + ячейка_в + 2, текст, кегль, цвет,
                   h_align="center", v_align="top", font=машина.шрифт())
    return холст.to_frame()


# ═════════════════════════ rsvg-convert ═════════════════════════

@command(
    "rsvg-convert",
    description="Render SVG files to PNG.",
    differences=["output format is PNG (-f png)"],
    result_codes=(0,),
    flags=[
        Flag("-w", "--width", param="width", takes_value=True, description="Width in pixels"),
        Flag("-h", "--height", param="height", takes_value=True, description="Height in pixels"),
        Flag("-z", "--zoom", param="zoom", takes_value=True, description="Zoom factor"),
        Flag("-x", "--x-zoom", param="x_zoom", takes_value=True, description="Horizontal zoom factor"),
        Flag("-y", "--y-zoom", param="y_zoom", takes_value=True, description="Vertical zoom factor"),
        Flag("-a", "--keep-aspect-ratio", param="keep_aspect", description="Keep the aspect ratio"),
        Flag("-b", "--background-color", param="background", takes_value=True,
             description="Background colour"),
        Flag("-o", "--output", param="output", takes_value=True, description="Output file"),
        Flag("-f", "--format", param="format", takes_value=True, description="Output format: png"),
        Flag("-d", "--dpi-x", param="dpi_x", takes_value=True, description="Horizontal resolution"),
        Flag("-p", "--dpi-y", param="dpi_y", takes_value=True, description="Vertical resolution"),
    ],
)
class RsvgConvert(_Файлы):
    @main
    async def run(self, ctx, *files, width=None, height=None, zoom=None, x_zoom=None, y_zoom=None,
                  keep_aspect=False, background=None, output=None, format=None, dpi_x=None,
                  dpi_y=None):
        mi = _mi()
        if format and format.lower() not in ("png",):
            raise CommandFailure(1, "Unknown output format.\n")
        if files:
            ответ = (await ctx.channel.call("read", [files[0]]))[0]
            if "error" in ответ:
                причина = "Permission denied" if ответ["error"] == "denied" else "No such file or directory"
                raise CommandFailure(1, 'Error reading file "%s": Error opening file %s: %s\n'
                                     % (files[0], files[0], причина))
            данные, имя = ответ["bytes"], files[0]
        else:
            данные, имя = ctx.data, "stdin"
        текст = данные.decode("utf-8", "replace")
        if "<svg" not in текст[:4096]:
            raise CommandFailure(1, "Error reading SVG %s: XML parse error: Error domain 1 code 4 on line 1 "
                                    "column 1 of data: Start tag expected, '<' not found\n\n" % имя)
        try:
            исходный = mi.render_svg(текст, supersample=2)
        except Exception as e:
            if isinstance(e, getattr(mi, "ImageError", ())):
                raise CommandFailure(1, "Error rendering SVG %s: %s\n" % (имя, "could not render"))
            raise
        кадр = исходный.to_frame()
        ш0, в0 = кадр.width, кадр.height
        ш, в = ш0, в0
        try:
            if zoom:
                ш, в = int(round(ш0 * float(zoom))), int(round(в0 * float(zoom)))
            if x_zoom:
                ш = int(round(ш0 * float(x_zoom)))
            if y_zoom:
                в = int(round(в0 * float(y_zoom)))
            if width and height:
                ш, в = int(width), int(height)
                if keep_aspect:
                    k = min(ш / ш0, в / в0)
                    ш, в = int(round(ш0 * k)), int(round(в0 * k))
            elif width:
                ш = int(width)
                в = int(round(в0 * ш / ш0))
            elif height:
                в = int(height)
                ш = int(round(ш0 * в / в0))
        except ValueError:
            raise CommandFailure(1, "Invalid size\n")
        if (ш, в) != (ш0, в0):
            # Векторное заново в нужном размере — поверх атрибутов width/height документа.
            кадр = _svg_в_размер(текст, ш, в, кадр)
        if background:
            кадр = _на_фон(кадр, _цвет(background))
        png = bytes(mi.encode_png(кадр))
        if output:
            беды = await ctx.channel.call("write", [{"path": output, "bytes": png}])
            if беды[0]:
                raise CommandFailure(1, "Error saving to file: %s\n" % output)
            return 0
        ctx.write(png)
        return 0


def _svg_в_размер(текст, ш, в, запасной):
    """Перерисовать SVG в размере ш×в: корневым width/height, с viewBox по исходному."""
    mi = _mi()
    м = re.search(r"<svg\b[^>]*>", текст, re.S)
    if not м:
        return mi.resize(запасной, ш, в)
    тег = м.group(0)
    if "viewBox" not in тег:
        шм = re.search(r'\bwidth="([\d.]+)', тег)
        вм = re.search(r'\bheight="([\d.]+)', тег)
        if шм and вм:
            тег = тег.replace("<svg", '<svg viewBox="0 0 %s %s"' % (шм.group(1), вм.group(1)), 1)
    тег = re.sub(r'\s(width|height)="[^"]*"', "", тег)
    тег = тег.replace("<svg", '<svg width="%d" height="%d" preserveAspectRatio="none"' % (ш, в), 1)
    try:
        return mi.render_svg(текст[:м.start()] + тег + текст[м.end():], supersample=2,
                             fit_max=max(2048, ш, в)).to_frame()
    except Exception:
        return mi.resize(запасной, ш, в)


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


_SCOPES_USAGE = "Usage: image-scopes PRESET INPUT OUTPUT.png [options]"


@command(
    "image-scopes",
    description="Measure a raster frame. Write a scope PNG and print numeric color readings. Run image-scopes --help for presets.",
    flags=[
        Flag("--help", param="help_request", description="Show presets and usage"),
        Flag("--frame", param="frame", takes_value=True, description="Zero-based frame index, default 0"),
        Flag("--rect", param="rect", takes_value=True, description="Source region WxH+X+Y in pixels"),
        Flag("--sampling", param="sampling", takes_value=True, description="fast or full, default fast"),
        Flag("--no-scales", param="no_scales", description="Hide scales, grid and reference targets"),
        Flag("--no-captions", param="no_captions", description="Hide captions below the plots"),
        Flag("--width", param="width", takes_value=True, description="PNG width in pixels"),
        Flag("--height", param="height", takes_value=True, description="PNG height in pixels"),
        Flag("--tone-layout", param="tone_layout", takes_value=True, description="overlay or parade"),
        Flag("--channel-layout", param="channel_layout", takes_value=True, description="overlay or parade"),
        Flag("--histogram-layout", param="histogram_layout", takes_value=True, description="Override the histogram layout"),
        Flag("--language", param="language", takes_value=True, description="en or ru, default en"),
    ],
)
class ImageScopes(_Файлы):
    @main
    async def run(self, ctx, *words, help_request=False, frame=None, rect=None, sampling=None,
                  no_scales=False, no_captions=False, width=None, height=None, tone_layout=None,
                  channel_layout=None, histogram_layout=None, language=None):
        mi = _mi()
        if help_request:
            modes = "\n".join("  " + ", ".join(presets) for presets in mi.COLOR_SCOPE_PRESETS.values())
            ctx.write(_SCOPES_USAGE + "\nPresets:\n" + modes + "\n"
                      "Options: --frame N --rect WxH+X+Y --sampling fast|full --width PX --height PX "
                      "--no-scales --no-captions --language en|ru\n"
                      "Layouts: --tone-layout overlay|parade --channel-layout overlay|parade\n"
                      "          --histogram-layout " + "|".join(mi.COLOR_SCOPE_LAYOUTS["histogram_layout"]) + "\n")
            return
        if len(words) != 3:
            raise CommandFailure(1, _SCOPES_USAGE + "\n")
        preset, path, output = words
        if not output.lower().endswith(".png") or posixpath.normpath(path) == posixpath.normpath(output):
            raise CommandFailure(1, "image-scopes: use a separate output file ending in .png\n")
        info = (await ctx.channel.call("info", [path]))[0]
        if info is None or info["directory"]:
            raise CommandFailure(1, f"image-scopes: cannot read raster {path!r}\n")
        org = mi.Homeostasis(mi.DEFAULT)
        try:
            with org.scope():
                size = info["size"]
                org.stress(1 + size // 8192)
                org.charge(2 * (size + 1))   # read and transfer buffers
                item = (await ctx.channel.call("read", [{"path": path, "size": size}]))[0]
                if "error" in item:
                    raise CommandFailure(1, f'image-scopes: {path!r}: {item["error"]}\n')
                org.release(2 * (size + 1))
                png, report = mi.color_scope_png(
                    item["bytes"], preset, homeostasis=org,
                    frame=0 if frame is None else frame, rect=rect,
                    sampling="fast" if sampling is None else sampling,
                    scales=not no_scales, captions=not no_captions, width=width, height=height,
                    tone_layout=tone_layout, channel_layout=channel_layout,
                    histogram_layout=histogram_layout, language="en" if language is None else language,
                )
                org.stress(1 + len(png) // 8192)
                org.charge(2 * len(png) + 8192)
                error = (await ctx.channel.call("write", [{"path": output, "bytes": png}]))[0]
                if error:
                    raise CommandFailure(1, f"image-scopes: {output!r}: {error}\n")
                ctx.write(report + "\n")
        except mi.ImageError as error:
            raise CommandFailure(1, f"image-scopes: {error}\n") from error


def _приложить_справки():
    for значение in list(globals().values()):
        if isinstance(значение, type):
            д = _объявление_спр(значение)
            if д is not None and д.cls is значение and д.name in _СПРАВКИ:
                правила = [dict(пр, команда=д.name) for пр in _СПРАВКИ[д.name]]
                _справки(значение, правила)

_СПРАВКИ = {'convert': [{'формы': ['-version', '--version'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                     'zlib\n',
              'err': '',
              'код': 0,
              'одна': False,
              'значение': None},
             {'формы': ['-help', '--help'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml zlib\n'
                     'Usage: convert-im6.q16 [options ...] file [ [options ...] file ...] [options '
                     '...] file\n'
                     '\n'
                     'Image Settings:\n'
                     '  -adjoin              join images into a single multi-image file\n'
                     '  -alpha option        activate, deactivate, reset, or set the alpha '
                     'channel\n'
                     '  -background color    background color\n'
                     '  -bordercolor color   border color\n'
                     '  -channel type        apply option to select image channels\n'
                     '  -colorspace type     alternate image colorspace\n'
                     '  -compose operator    set image composite operator\n'
                     '  -define format:option\n'
                     '                       define one or more image format options\n'
                     '  -delay value         display the next image after pausing\n'
                     '  -density geometry    horizontal and vertical density of the image\n'
                     '  -depth value         image depth\n'
                     '  -dispose method      layer disposal method\n'
                     '  -fill color          color to use when filling a graphic primitive\n'
                     '  -filter type         use this filter when resizing an image\n'
                     '  -font name           render text with this font\n'
                     '  -fuzz distance       colors within this distance are considered equal\n'
                     '  -gravity type        horizontal and vertical text placement\n'
                     '  -interlace type      type of image interlacing scheme\n'
                     '  -limit type value    pixel cache resource limit\n'
                     '  -loop iterations     add Netscape loop extension to your GIF animation\n'
                     '  -pointsize value     font point size\n'
                     '  -quality value       JPEG/MIFF/PNG compression level\n'
                     '  -quiet               suppress all warning messages\n'
                     '  -sampling-factor geometry\n'
                     '                       horizontal and vertical sampling factor\n'
                     '  -size geometry       width and height of image\n'
                     '  -stroke color        graphic primitive stroke color\n'
                     '  -strokewidth value   graphic primitive stroke width\n'
                     '  -units type          the units of image resolution\n'
                     '  -verbose             print detailed information about the image\n'
                     '\n'
                     'Image Operators:\n'
                     '  -alpha option        on, activate, off, deactivate, set, opaque, copy\n'
                     '                       transparent, extract, background, or shape\n'
                     '  -annotate geometry text\n'
                     '                       annotate the image with text\n'
                     '  -auto-level          automagically adjust color levels of image\n'
                     '  -auto-orient         automagically orient (rotate) image\n'
                     '  -blur geometry       reduce image noise and reduce detail levels\n'
                     '  -border geometry     surround image with a border of color\n'
                     '  -bordercolor color   border color\n'
                     '  -brightness-contrast geometry\n'
                     '                       improve brightness / contrast of the image\n'
                     '  -convolve coefficients\n'
                     '                       apply a convolution kernel to the image\n'
                     '  -draw string         annotate the image with a graphic primitive\n'
                     '  -edge radius         apply a filter to detect edges in the image\n'
                     '  -emboss radius       emboss an image\n'
                     '  -extent geometry     set the image size\n'
                     '  -flip                flip image vertically\n'
                     '  -flop                flop image horizontally\n'
                     '  -gamma value         level of gamma correction\n'
                     '  -gaussian-blur geometry\n'
                     '                       reduce image noise and reduce detail levels\n'
                     '  -geometry geometry   preferred size or location of the image\n'
                     '  -level value         adjust the level of image contrast\n'
                     '  -monochrome          transform image to black and white\n'
                     '  -negate              replace every pixel with its complementary color \n'
                     '  -normalize           transform image to span the full range of colors\n'
                     '  -posterize levels    reduce the image to a limited number of color levels\n'
                     '  -resize geometry     resize the image\n'
                     '  -rotate degrees      apply Paeth rotation to the image\n'
                     '  -sample geometry     scale image with pixel sampling\n'
                     '  -scale geometry      scale the image\n'
                     '  -sharpen geometry    sharpen the image\n'
                     '  -shave geometry      shave pixels from the image edges\n'
                     '  -solarize threshold  negate all pixels above the threshold level\n'
                     '  -strip               strip image of all profiles and comments\n'
                     '  -threshold value     threshold the image\n'
                     '  -thumbnail geometry  create a thumbnail of the image\n'
                     '  -transpose           flip image vertically and rotate 90 degrees\n'
                     '  -transverse          flop image horizontally and rotate 270 degrees\n'
                     '  -trim                trim image edges\n'
                     '  -type type           image type\n'
                     '\n'
                     'Image Sequence Operators:\n'
                     '  -append              append an image sequence\n'
                     '  -coalesce            merge a sequence of images\n'
                     '  -combine             combine a sequence of images\n'
                     '  -composite           composite image\n'
                     '  -crop geometry       cut out a rectangular region of the image\n'
                     '  -flatten             flatten a sequence of images\n'
                     '  -layers method       optimize, merge, or compare image layers\n'
                     '  -separate            separate an image channel into a grayscale image\n'
                     '  -write filename      write images to this file\n'
                     '\n'
                     'Miscellaneous Options:\n'
                     '  -help                print program options\n'
                     '  -list type           print a list of supported option arguments\n'
                     '  -version             print version information\n'
                     '\n'
                     "By default, the image format of `file' is determined by its magic\n"
                     'number.  To specify a particular image format, precede the filename\n'
                     'with an image format name and a colon (i.e. ps:image) or specify the\n'
                     "image type as the filename suffix (i.e. image.ps).  Specify 'file' as\n"
                     "'-' for standard input or output.\n",
              'err': 'convert-im6.q16: missing required argument  @ '
                     'error/convert.c/ConvertImageCommand/545.\n',
              'код': 1,
              'одна': False,
              'значение': None},
             {'формы': ['-list', '--list'],
              'out': '',
              'err': '',
              'код': 0,
              'одна': False,
              'значение': 'format'}],
 'identify': [{'формы': ['-version', '--version'],
               'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                      'https://legacy.imagemagick.org\n'
                      'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                      'License: https://imagemagick.org/script/license.php\n'
                      'Features: Cipher DPC Modules OpenMP(4.5) \n'
                      'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                      'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                      'zlib\n',
               'err': '',
               'код': 0,
               'одна': False,
               'значение': None},
              {'формы': ['-help', '--help'],
               'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                      'https://legacy.imagemagick.org\n'
                      'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                      'License: https://imagemagick.org/script/license.php\n'
                      'Features: Cipher DPC Modules OpenMP(4.5) \n'
                      'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                      'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                      'zlib\n'
                      'Usage: identify-im6.q16 [options ...] file [ [options ...] file ... ]\n'
                      '\n'
                      'Image Settings:\n'
                      '  -define format:option\n'
                      '                       define one or more image format options\n'
                      '  -density geometry    horizontal and vertical density of the image\n'
                      '  -format "string"     output formatted image characteristics\n'
                      '  -list type           Color, Configure, Delegate, Format, Magic, Module,\n'
                      '                      Resource, or Type\n'
                      '  -format "string"     output formatted image characteristics\n'
                      '  -ping                efficiently determine image attributes\n'
                      '  -quiet               suppress all warning messages\n'
                      '  -verbose             print detailed information about the image\n'
                      '\n'
                      'Miscellaneous Options:\n'
                      '  -help                print program options\n'
                      '  -list type           print a list of supported option arguments\n'
                      '  -version             print version information\n'
                      '\n'
                      "By default, the image format of `file' is determined by its magic\n"
                      'number.  To specify a particular image format, precede the filename\n'
                      'with an image format name and a colon (i.e. ps:image) or specify the\n'
                      "image type as the filename suffix (i.e. image.ps).  Specify 'file' as\n"
                      "'-' for standard input or output.\n",
               'err': '',
               'код': 0,
               'одна': False,
               'значение': None},
              {'формы': ['-list', '--list'],
               'out': '',
               'err': '',
               'код': 0,
               'одна': False,
               'значение': 'format'}],
 'montage': [{'формы': ['-version', '--version'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                     'zlib\n',
              'err': '',
              'код': 0,
              'одна': False,
              'значение': None},
             {'формы': ['-help', '--help'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml zlib\n'
                     'Usage: montage-im6.q16 [options ...] file [ [options ...] file ...] file\n'
                     '\n'
                     'Image Settings:\n'
                     '  -bordercolor color   border color\n'
                     '  -define format:option\n'
                     '                       define one or more image format options\n'
                     '  -fill color          color to use when filling a graphic primitive\n'
                     '  -font name           render text with this font\n'
                     '  -geometry geometry   preferred tile and border sizes\n'
                     '  -gravity direction   which direction to gravitate towards\n'
                     '  -label string        assign a label to an image\n'
                     '  -pointsize value     font point size\n'
                     '  -quality value       JPEG/MIFF/PNG compression level\n'
                     '  -quiet               suppress all warning messages\n'
                     '  -tile geometry       number of tiles per row and column\n'
                     '  -title string        decorate the montage image with a title\n'
                     '\n'
                     'Image Operators:\n'
                     '  -border geometry     surround image with a border of color\n'
                     '  -resize geometry     resize the image\n'
                     '  -strip               strip image of all profiles and comments\n'
                     '\n'
                     'Miscellaneous Options:\n'
                     '  -help                print program options\n'
                     '  -list type           print a list of supported option arguments\n'
                     '  -version             print version information\n'
                     '\n'
                     'In addition to those listed above, you can specify these standard X\n'
                     'resources as command line options:  -background, -bordercolor,\n'
                     '-borderwidth, -font, -mattecolor, or -title\n'
                     '\n'
                     "By default, the image format of `file' is determined by its magic\n"
                     'number.  To specify a particular image format, precede the filename\n'
                     'with an image format name and a colon (i.e. ps:image) or specify the\n'
                     "image type as the filename suffix (i.e. image.ps).  Specify 'file' as\n"
                     "'-' for standard input or output.\n",
              'err': 'montage-im6.q16: missing required argument  @ '
                     'error/montage.c/MontageImageCommand/331.\n',
              'код': 1,
              'одна': False,
              'значение': None}],
 'composite': [{'формы': ['-version', '--version'],
                'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                       'https://legacy.imagemagick.org\n'
                       'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                       'License: https://imagemagick.org/script/license.php\n'
                       'Features: Cipher DPC Modules OpenMP(4.5) \n'
                       'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng '
                       'jp2 jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                       'zlib\n',
                'err': '',
                'код': 0,
                'одна': False,
                'значение': None},
               {'формы': ['-help', '--help'],
                'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                       'https://legacy.imagemagick.org\n'
                       'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                       'License: https://imagemagick.org/script/license.php\n'
                       'Features: Cipher DPC Modules OpenMP(4.5) \n'
                       'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng '
                       'jp2 jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                       'zlib\n'
                       'Usage: composite-im6.q16 [options ...] image [options ...] composite\n'
                       '  [ [options ...] mask ] [options ...] composite\n'
                       '\n'
                       'Image Settings:\n'
                       '  -compose operator    composite operator\n'
                       '  -define format:option\n'
                       '                       define one or more image format options\n'
                       '  -depth value         image depth\n'
                       '  -gravity type        which direction to gravitate towards\n'
                       '  -quality value       JPEG/MIFF/PNG compression level\n'
                       '  -quiet               suppress all warning messages\n'
                       '  -tile                repeat composite operation across and down image\n'
                       '\n'
                       'Image Operators:\n'
                       '  -blend geometry      blend images\n'
                       '  -dissolve value      dissolve the two images a given percent\n'
                       '  -geometry geometry   location of the composite image\n'
                       '  -resize geometry     resize the image\n'
                       '  -strip               strip image of all profiles and comments\n'
                       '  -watermark geometry  percent brightness and saturation of a watermark\n'
                       '  -write filename      write images to this file\n'
                       '\n'
                       'Miscellaneous Options:\n'
                       '  -help                print program options\n'
                       '  -list type           print a list of supported option arguments\n'
                       '  -version             print version information\n'
                       '\n'
                       "By default, the image format of `file' is determined by its magic\n"
                       'number.  To specify a particular image format, precede the filename\n'
                       'with an image format name and a colon (i.e. ps:image) or specify the\n'
                       "image type as the filename suffix (i.e. image.ps).  Specify 'file' as\n"
                       "'-' for standard input or output.\n",
                'err': 'composite-im6.q16: missing required argument  @ '
                       'error/composite.c/CompositeImageCommand/449.\n',
                'код': 1,
                'одна': False,
                'значение': None}],
 'compare': [{'формы': ['-version', '--version'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml '
                     'zlib\n',
              'err': '',
              'код': 0,
              'одна': False,
              'значение': None},
             {'формы': ['-help', '--help'],
              'out': 'Version: ImageMagick 6.9.12-98 Q16 x86_64 18038 '
                     'https://legacy.imagemagick.org\n'
                     'Copyright: (C) 1999 ImageMagick Studio LLC\n'
                     'License: https://imagemagick.org/script/license.php\n'
                     'Features: Cipher DPC Modules OpenMP(4.5) \n'
                     'Delegates (built-in): bzlib djvu fftw fontconfig freetype heic jbig jng jp2 '
                     'jpeg lcms lqr ltdl lzma openexr pangocairo png raw tiff webp wmf x xml zlib\n'
                     'Usage: compare-im6.q16 [options ...] image reconstruct difference\n'
                     '\n'
                     'Image Settings:\n'
                     '  -compose operator    set image composite operator\n'
                     '  -define format:option\n'
                     '                       define one or more image format options\n'
                     '  -fuzz distance       colors within this distance are considered equal\n'
                     '  -highlight-color color\n'
                     '                       emphasize pixel differences with this color\n'
                     '  -metric type         measure differences between images with this metric\n'
                     '  -quiet               suppress all warning messages\n'
                     '  -version             print version information\n'
                     '\n'
                     'Miscellaneous Options:\n'
                     '  -help                print program options\n'
                     '  -list type           print a list of supported option arguments\n'
                     '\n'
                     "By default, the image format of `file' is determined by its magic\n"
                     'number.  To specify a particular image format, precede the filename\n'
                     'with an image format name and a colon (i.e. ps:image) or specify the\n'
                     "image type as the filename suffix (i.e. image.ps).  Specify 'file' as\n"
                     "'-' for standard input or output.\n",
              'err': 'compare-im6.q16: missing required argument  @ '
                     'error/compare.c/CompareImageCommand/296.\n',
              'код': 2,
              'одна': False,
              'значение': None}],
 'rsvg-convert': [{'формы': ['-v', '--version'],
                   'out': 'rsvg-convert version 2.58.0\n',
                   'err': '',
                   'код': 0,
                   'одна': False,
                   'значение': None},
                  {'формы': ['-?', '--help'],
                   'out': 'Convert SVG files to other image formats\n'
                          '\n'
                          'Usage: rsvg-convert [OPTIONS] [FILE]...\n'
                          '\n'
                          'Arguments:\n'
                          '  [FILE]...  The input file(s) to convert, you can use - for stdin\n'
                          '\n'
                          'Options:\n'
                          '  -?, --help                         Display the help\n'
                          '  -v, --version                      Display the version information\n'
                          '  -d, --dpi-x <number>               Pixels per inch [default: 96]\n'
                          '  -p, --dpi-y <number>               Pixels per inch [default: 96]\n'
                          '  -x, --x-zoom <number>              Horizontal zoom factor\n'
                          '  -y, --y-zoom <number>              Vertical zoom factor\n'
                          '  -z, --zoom <number>                Zoom factor\n'
                          '  -w, --width <length>               Width [defaults to the width of '
                          'the SVG]\n'
                          '  -h, --height <length>              Height [defaults to the height of '
                          'the SVG]\n'
                          '  -f, --format <format>              Output format [default: png] '
                          '[possible values: png, pdf, pdf1.7, pdf1.6, pdf1.5, pdf1.4, ps, eps, '
                          'svg]\n'
                          '  -o, --output <output>              Output filename [defaults to '
                          'stdout]\n'
                          '  -a, --keep-aspect-ratio            Preserve the aspect ratio\n'
                          '  -b, --background-color <color>     Set the background color using a '
                          'CSS color spec [default: none]\n',
                   'err': '',
                   'код': 0,
                   'одна': False,
                   'значение': None}],
 'jp2a': [{'формы': ['-h', '--help'],
           'out': '',
           'err': 'jp2a 1.1.1\n'
                  'Copyright 2006-2016 Christian Stigen Larsen\n'
                  'and 2020 Christoph Raitzig\n'
                  'Distributed under the GNU General Public License (GPL) v2.\n'
                  '\n'
                  'Usage: jp2a [ options ] [ file(s) | URL(s) ]\n'
                  '\n'
                  'Convert files or URLs from JPEG/PNG format to ASCII.\n'
                  '\n'
                  'OPTIONS\n'
                  '  -b, --border      Print a border around the output image.\n'
                  '      --chars=...   Select character palette used to paint the image.\n'
                  '                    Leftmost character corresponds to black pixel, right-\n'
                  '                    most to white.  Minimum two characters must be specified.\n'
                  '  -x, --flipx       Flip image in X direction.\n'
                  '  -y, --flipy       Flip image in Y direction.\n'
                  '      --height=N    Set output height, calculate width from aspect ratio.\n'
                  '  -h, --help        Print program help.\n'
                  '  -i, --invert      Invert output image.  Use if your display has a dark\n'
                  '                    background.\n'
                  '      --background=dark   These are just mnemonics whether to use --invert\n'
                  '      --background=light  or not.  If your console has light characters on\n'
                  '                    a dark background, use --background=dark.\n'
                  '      --output=...  Write output to file.\n'
                  '      --size=WxH    Set output width and height.\n'
                  '  -V, --version     Print program version.\n'
                  '      --width=N     Set output width, calculate height from ratio.\n'
                  '\n'
                  "  The default mode is `jp2a --term-fit --background=dark'.\n"
                  '  See the man-page for jp2a for more detailed help text.\n'
                  '\n'
                  'Project homepage on https://github.com/Talinx/jp2a\n'
                  'Report bugs to <chris-r@posteo.net>\n',
           'код': 0,
           'одна': False,
           'значение': None}]}

_ТЕКСТЫ_СПРАВОК = {'список': '   Format  Module    Mode  Description\n'
           '-------------------------------------------------------------------------------\n'
           '     APNG  VIDEO     rw+   Animated Portable Network Graphics\n'
           '      BMP* BMP       r--   Microsoft Windows bitmap image\n'
           '     BMP2* BMP       r--   Microsoft Windows bitmap image (V2)\n'
           '     BMP3* BMP       r--   Microsoft Windows bitmap image (V3)\n'
           '      CUR* ICON      r--   Microsoft icon\n'
           '      EMF* EMF       r--   Windows Enhanced Meta File\n'
           '      GIF* GIF       rw+   CompuServe graphics interchange format\n'
           '    GIF87* GIF       r--   CompuServe graphics interchange format (version 87a)\n'
           '      ICB* TGA       r--   Truevision Targa image\n'
           '      ICO* ICON      r-+   Microsoft icon\n'
           '     ICON* ICON      r--   Microsoft icon\n'
           '      JPE* JPEG      r--   Joint Photographic Experts Group JFIF format (libjpeg-turbo '
           '2.1.5)\n'
           '     JPEG* JPEG      rw-   Joint Photographic Experts Group JFIF format (libjpeg-turbo '
           '2.1.5)\n'
           '      JPG* JPEG      rw-   Joint Photographic Experts Group JFIF format (libjpeg-turbo '
           '2.1.5)\n'
           '      PBM* PNM       r-+   Portable bitmap format (black and white)\n'
           '      PCX* PCX       r--   ZSoft IBM PC Paintbrush\n'
           '      PGM* PNM       r-+   Portable graymap format (gray scale)\n'
           '      PNG* PNG       rw-   Portable Network Graphics (libpng 1.6.43)\n'
           '      PNM* PNM       r-+   Portable anymap\n'
           '      PPM* PNM       r-+   Portable pixmap format (color)\n'
           '      QOI* QOI       r--   Quite OK image format\n'
           '      SVG  SVG       r--   Scalable Vector Graphics (RSVG 2.58.0)\n'
           '      TGA* TGA       r--   Truevision Targa image\n'
           '     TIFF* TIFF      r-+   Tagged Image File Format (LIBTIFF, Version 4.5.1)\n'
           '      VDA* TGA       r--   Truevision Targa image\n'
           '      VST* TGA       r--   Truevision Targa image\n'
           '      WMF* WMF       r--   Windows Meta File\n'
           '      XBM* XBM       r--   X Windows system bitmap (black and white)\n'
           '      XPM* XPM       r--   X Windows system pixmap (color)\n'
           '\n'
           '* native blob support\n'
           'r read support\n'
           'w write support\n'
           '+ support for multiple images\n'}
_ПРЕФИКСЫ_СПРАВОК = {'convert': 'convert-im6.q16', 'identify': 'identify-im6.q16'}

_приложить_справки()
# ═════════════════════════ конец: версии и справки ═════════════════════════
