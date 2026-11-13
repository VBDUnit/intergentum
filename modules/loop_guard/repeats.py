# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точный повтор в самом конце текста — общий поиск для подстрочного детектора (D2), сверла и закрытия размышления.

Критерий петли (решение владельца 12.11): блок текста повторён подряд точь-в-точь, без вставок между повторами, и
упирается в конец потока. Ищется детектором повторений ядра (`kernel_find_repetition_atomic`) на двух уровнях:

- **символами** — по хвосту в `window` символов: ловит короткие блоки (фраза, строка, кусок слова);
- **единицами** — по последовательности законченных строк и предложений всего текста: ловит длинные блоки (абзац в
  тысячу символов пять раз в окно символов не помещается — потолок ядра 8192 элемента). Единицы сравниваются точно;
  недописанный хвост после последней законченной единицы обязан быть началом следующей копии — иначе модель уже вышла
  из повтора, и это не петля.

Результат — `Loop`: где начинается повторённая часть, длина блока в символах и сколько раз он повторён подряд."""
import dataclasses
import re

#: Конец единицы: перевод строки или конец предложения с пробелом после (постоянный шаблон кода — `re` законен).
UNIT_END = re.compile(r'\n+|(?<=[.!?…。！？])[ \t]+')
#: Сколько последних единиц смотреть: петля длиннее — уже давно была бы поймана.
UNIT_CAP = 2048


@dataclasses.dataclass(frozen=True, slots=True)
class Loop:
    start: int          # позиция начала повторённой части (первое вхождение блока)
    period: int         # длина блока в символах
    repeats: int        # сколько раз блок повторён подряд, до конца текста
    pattern: str        # сам блок


def units(text, cache=None):
    """Законченные единицы текста → `(начала, тексты, начало недописанного хвоста)`. `cache` — записная книжка того же
    растущего текста (поле потока): разобранные единицы не разбираются заново, только хвост после последней; текст
    стал короче — разбор с начала."""
    if cache is None or cache.get('length', 0) > len(text):
        starts, pieces, position = [], [], 0
    else:
        starts, pieces, position = cache.get('starts', []), cache.get('pieces', []), cache.get('rest', 0)
    for match in UNIT_END.finditer(text, position):
        if match.start() > position:
            starts.append(position)
            pieces.append(text[position:match.start()])
        position = match.end()
    if cache is not None:
        cache.update(starts=starts, pieces=pieces, rest=position, length=len(text))
    return starts, pieces, position


def by_chars(ctx, text, window, min_period=1):
    tail = text[-window:]
    repetition = ctx.kernel_find_repetition_atomic(tail, min_period, 2)
    if repetition is None:
        return None
    return Loop(len(text) - repetition.length, repetition.period, repetition.repeats, ''.join(repetition.pattern))


def by_units(ctx, text, min_period=1, cache=None):
    starts, pieces, rest = units(text, cache)
    if len(pieces) > UNIT_CAP:
        starts, pieces = starts[-UNIT_CAP:], pieces[-UNIT_CAP:]
    repetition = ctx.kernel_find_repetition_atomic(tuple(pieces), 1, 2)
    if repetition is None:
        return None
    count = len(pieces)
    first = count - repetition.length
    period = starts[count - repetition.period] - starts[count - 2 * repetition.period]
    if period < min_period:
        return None
    pattern = text[starts[first]:starts[first] + period]
    if not pattern.startswith(text[rest:]):
        return None                                      # хвост — не начало следующей копии: из повтора уже вышли
    return Loop(starts[first], period, repetition.repeats, pattern)


def find(ctx, text, window, min_period=1, cache=None):
    """Повтор в конце `text` → `Loop`, покрывающий больше текста (символами или единицами), или `None`. `cache` — для
    растущего поля потока (см. `units`)."""
    found = [loop for loop in (by_chars(ctx, text, window, min_period), by_units(ctx, text, min_period, cache))
             if loop]
    return max(found, key=lambda loop: (loop.repeats * loop.period, loop.repeats)) if found else None
