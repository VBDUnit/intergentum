# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.names — короткие имена граней для агента: алфавит и запись номера (АРХ §23.3, ТЗ_ТЕКСТ_И_ИМЕНА И1).

Алфавит выбран ИЗМЕРЕНИЕМ: каждый знак-кандидат рисуется шрифтом подписей (`LABEL_FONT`) на
минимальном кегле (`MIN_LABEL_CAP`, высота прописной в пикселях), пары ближе `ALPHABET_THRESHOLD`
теряют букву (`image.text.distinguishable`). Гейт `test_names.py` пересчитывает замер и требует
совпадения с `ALPHABET`. Раз выбранный алфавит НЕ меняется: имена в старых логах агента поплыли бы;
смена — только с новой `ALPHABET_VERSION` (реестр сцены хранит версию).

Имя по номеру — биективная запись: сначала однознаковые (`1…9`, затем буквы), потом двузначные с
`10`; ноль первым знаком не бывает. Константы — неизменяемые строки и кортежи (ARCHITECTURE п.9).
"""
from .errors import MalformedError

#: шрифт подписей — семейство и начертание встроенных шрифтов (`image/font.py`)
LABEL_FONT = ("sans", "r")
#: минимальный кегль подписи — высота прописной, px: наименьший, при котором цифры попарно дальше порога
MIN_LABEL_CAP = 7
#: порог различимости: доля различающегося покрытия масок (`image.text.glyph_distance`)
ALPHABET_THRESHOLD = 0.35
DIGITS = "0123456789"
#: кандидаты: цифры и заглавные латинские; O, Q, D убраны заранее (≈ 0 на мелком кегле, АРХ §23.3)
CANDIDATES = DIGITS + "ABCEFGHIJKLMNPRSTUVWXYZ"
#: алфавит версии 1 — результат замера 2026-10-11 (Noto Sans Regular, прописная 7 px, порог 0.35)
ALPHABET = "0123456789ABCHIJKLMNTUVWXYZ"
ALPHABET_VERSION = 1


def name_of(number):
    """Номер ≥ 1 → короткое имя."""
    if not isinstance(number, int) or isinstance(number, bool) or number < 1 or number.bit_length() > 63:
        raise MalformedError("name: the number is an integer from 1 to 2⁶³")
    n = len(ALPHABET)
    k = number - 1
    length = 1
    block = n - 1
    while k >= block:
        k -= block
        length += 1
        block *= n
    rest = []
    for _ in range(length - 1):
        k, r = divmod(k, n)
        rest.append(ALPHABET[r])
    return ALPHABET[1 + k] + "".join(reversed(rest))


def number_of(name):
    """Короткое имя → номер (обратное к `name_of`)."""
    if not isinstance(name, str) or not name or len(name) > 16:
        raise MalformedError("name: a non-empty string of up to 16 characters")
    n = len(ALPHABET)
    idx = []
    for c in name:
        i = ALPHABET.find(c)
        if i < 0:
            raise MalformedError("name: character %r is not in the alphabet" % c)
        idx.append(i)
    if idx[0] == 0:
        raise MalformedError("name: zero cannot be the first character")
    k = idx[0] - 1
    for i in idx[1:]:
        k = k * n + i
    block = n - 1
    for _ in range(len(name) - 1):
        k += block
        block *= n
    return k + 1
