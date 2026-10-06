# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание кодировки текста по образцу — утилита ядра (арх 040 §6.3; записка `design_text_render.md` §8).

Система обязана корректно работать с чужими файлами любой кодировки: ядру это нужно самому (свои настройки,
включения файлов), главный потребитель — модуль файлов (автодетект при чтении, preserve-запись). Чистая функция
над байтами образца, без обращений к миру. Результат — `(имя кодека Python, уверенность 0–1)`: имя годится для
`bytes.decode`.

Порядок: BOM (UTF-32 раньше UTF-16: BOM UTF-32 LE начинается с BOM UTF-16 LE) → строгий UTF-8 (обрезанный на
конце образца многобайтовый символ допустим — образец режет вызывающий где попало) → частотная оценка
однобайтовых кириллических cp1251 / koi8-r / cp866 → фолбэк latin-1 (декодирует любые байты).
"""
import codecs

#: Размер образца. Физика: канон 040 §6.3 — «по образцу ≤ 2 КБ»; на 2 КБ русского текста — около тысячи букв,
#: частотной оценке этого с избытком. Дальше образец не читается: это выборка, а не данные.
SAMPLE_BYTES = 2048
#: Частые строчные русские буквы (по убыванию частоты в корпусах); верхняя часть — с весом выше.
_FREQUENT = 'оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё'
_TOP = frozenset(_FREQUENT[:10])
_LOWER = frozenset(_FREQUENT)
_UPPER = frozenset(_FREQUENT.upper())
_SINGLE_BYTE = ('cp1251', 'koi8-r', 'cp866')
#: Доля кириллицы среди букв, ниже которой текст считается латинским. Физика: в русском тексте буквы почти все
#: кириллические (английские вкрапления — единицы процентов); во французском или немецком в однобайтовой
#: кодировке старшие байты — редкие акценты среди латиницы, их доля — единицы процентов. Середина отделяет оба.
_CYRILLIC_SHARE = 0.5
_BOMS = ((codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'), (codecs.BOM_UTF8, 'utf-8-sig'),
         (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16'))


def _utf8(sample):
    try:
        codecs.getincrementaldecoder('utf-8')().decode(sample, final=False)
    except UnicodeDecodeError:
        return False
    return True


def _score(sample, codec):
    """Очки кодировки по символам из старших байтов: частая строчная буква — 2, строчная — 1, заглавная — 0.3,
    прочее — −1 (псевдографика и знаки на месте букв — признак чужой кодировки)."""
    text = sample.decode(codec)
    score = 0.0
    for byte, char in zip(sample, text):
        if byte < 0x80:
            continue
        if char in _TOP:
            score += 2
        elif char in _LOWER:
            score += 1
        elif char in _UPPER:
            score += 0.3
        else:
            score -= 1
    return score


def detect_text_encoding(sample):
    """`(имя кодека, уверенность)` по первым `SAMPLE_BYTES` байтам образца."""
    if not isinstance(sample, (bytes, bytearray, memoryview)):
        raise TypeError(f'образец — байты, получено {type(sample).__name__}')
    sample = bytes(sample[:SAMPLE_BYTES])
    if not sample:
        return 'utf-8', 0.0
    for bom, name in _BOMS:
        if sample.startswith(bom):
            return name, 1.0
    if _utf8(sample):
        return 'utf-8', 1.0
    high = sum(1 for byte in sample if byte >= 0x80)
    letters = high + sum(1 for byte in sample if 0x61 <= (byte | 0x20) <= 0x7A)      # + латинские буквы ASCII
    if letters and high / letters >= _CYRILLIC_SHARE:
        ranked = sorted(((_score(sample, codec), codec) for codec in _SINGLE_BYTE), reverse=True)
        best, codec = ranked[0]
        if best > 0:
            margin = (best - max(ranked[1][0], 0.0)) / best
            return codec, round(min(1.0, 0.5 + margin / 2), 3)
    return 'latin-1', 0.3
