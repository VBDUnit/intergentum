# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нечёткое попадание (арх §7, v26.54 — обязательно): агенты промахиваются в именах файлов, заголовках разделов и
кусках текста; тул попадает туда, куда целились, и говорит, куда попал.

Механика одна на модуль: своё расстояние Левенштейна с отсечением по порогу (без зависимостей), сходство
`1 − расстояние / длина длинной строки`. Попадание однозначно, если лучший кандидат не ниже `[fuzzy].threshold` и
второй хуже лучшего не меньше чем на `[fuzzy].margin`; иначе — отказ с до `[fuzzy].suggest_count` похожими.

Чистые функции над строками: кандидатов (листинг папки, заголовки файла) готовит вызывающий. Применяется только в
телах тулов — акты, их обёртки, публичные функции и утверждения сравнивают строго (арх §7 «Где НЕ применяется»)."""
import dataclasses
import re

#: Номер раздела в начале заголовка: `2.`, `2.1.`, `2.1`, `IV.` не трогаем (римские — часть имени).
_NUMBERING = re.compile(r'^\d+(?:\.\d+)*\.?\s+')
#: Хвостовые пометки в квадратных скобках: `[🔧 v26.54]`, `[v26.13]`.
_TAIL_MARKS = re.compile(r'(?:\s*\[[^\]]*\])+\s*$')
_SPACES = re.compile(r'\s+')


@dataclasses.dataclass(frozen=True)
class Pick:
    """Исход выбора: `exact` / `fuzzy` (взят `choice` со сходством `similarity`) / `none` / `ambiguous`;
    `similar` — похожие по убыванию сходства для текста ошибки."""
    kind: str
    choice: object = None
    similarity: float = 0.0
    similar: tuple = ()


def distance(left, right, limit=None):
    """Расстояние Левенштейна; `limit` — отсечение: больше — вернуть `limit + 1` (дальше считать незачем)."""
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    if limit is not None and len(left) - len(right) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for row, char in enumerate(left, 1):
        current = [row]
        best = row
        for column, other in enumerate(right, 1):
            value = min(previous[column] + 1, current[column - 1] + 1, previous[column - 1] + (char != other))
            current.append(value)
            if value < best:
                best = value
        if limit is not None and best > limit:
            return limit + 1
        previous = current
    return previous[-1]


def similarity(left, right, threshold=0.0):
    """Сходство 0–1; ниже `threshold` считать точно не нужно — тогда ответ лишь «меньше порога»."""
    longest = max(len(left), len(right))
    if longest == 0:
        return 1.0
    limit = int((1.0 - threshold) * longest) if threshold > 0 else None
    found = distance(left, right, limit)
    return max(0.0, 1.0 - found / longest)


def percent(value):
    return int(value * 100)


def pick(wanted, candidates, threshold, margin, suggest, *, key=str, normalize=None):
    """Кандидат для `wanted`: точное совпадение (после `normalize`, если дана) → лучший по сходству с запасом
    однозначности. Несколько точных — `ambiguous`."""
    prepare = normalize or (lambda text: text)
    target = prepare(wanted)
    exact = [candidate for candidate in candidates if prepare(key(candidate)) == target]
    if len(exact) == 1:
        return Pick('exact', exact[0], 1.0)
    if len(exact) > 1:
        return Pick('ambiguous', similar=tuple(exact[:suggest]))
    scored = sorted(((similarity(target, prepare(key(candidate)), threshold * 0.8), index, candidate)
                     for index, candidate in enumerate(candidates)), key=lambda item: (-item[0], item[1]))
    similar = tuple(candidate for score, _index, candidate in scored if score >= threshold)[:suggest]
    if not scored or scored[0][0] < threshold:
        return Pick('none', similar=similar)
    best = scored[0][0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    if best - second < margin:
        return Pick('ambiguous', similar=similar)
    return Pick('fuzzy', scored[0][2], best, similar)


def normalize_heading(text):
    """Заголовок markdown для сравнения (арх §7): без `#`, без нумерации, без хвостовых пометок в скобках, без
    `**`/`_`/обратных кавычек, без двоеточия в конце, регистр не важен."""
    value = text.strip().lstrip('#').strip()
    value = _TAIL_MARKS.sub('', value)
    value = value.replace('**', '').replace('`', '').replace('__', '').strip('_* ')
    value = _NUMBERING.sub('', value)
    value = value.rstrip(':').strip()
    return _SPACES.sub(' ', value).casefold()


def _word_char(char):
    return char.isalnum() or char == '_'


def word_inside(needle, haystack):
    """`needle` входит в `haystack` целым словом (без регулярки: текст — от агента)."""
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        if (start == 0 or not _word_char(haystack[start - 1])) and (end == len(haystack) or not _word_char(haystack[end])):
            return True
        start = haystack.find(needle, start + 1)
    return False


def pick_heading(wanted, headings, threshold, margin, suggest, *, key=str):
    """Заголовок раздела (арх §7): нормализованное точное → единственный, что начинается с искомого или содержит его
    целым словом → Левенштейн с порогом и запасом."""
    target = normalize_heading(wanted)
    normalized = [(normalize_heading(key(heading)), heading) for heading in headings]
    exact = [heading for text, heading in normalized if text == target]
    if len(exact) == 1:
        return Pick('exact', exact[0], 1.0)
    if len(exact) > 1:
        return Pick('ambiguous', similar=tuple(exact[:suggest]))
    if target:
        partial = [heading for text, heading in normalized if text.startswith(target) or word_inside(target, text)]
        if len(partial) == 1:
            return Pick('fuzzy', partial[0], similarity(target, normalize_heading(key(partial[0]))))
        if len(partial) > 1:
            return Pick('ambiguous', similar=tuple(partial[:suggest]))
    return pick(wanted, headings, threshold, margin, suggest, key=key, normalize=normalize_heading)
