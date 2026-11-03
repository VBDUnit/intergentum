# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исход оценки вызова (ТЗ 2.3 §2.6, решение архитектора 20.10, второй круг): плоскость «похожесть × отрыв».

Похожесть `s1` — на лучший тул; отрыв `r = (s1 − s2) / s1` — доля, 0..1 при любой похожести. Плоскость — сетка-картинка
из настроек: строки сверху вниз — отрыв от 1 к 0, буквы слева направо — похожесть от 0 к 1; буква клетки — исход.
Свести всё в одно число нельзя: «похож на два тула сразу» и «ни на что не похож» дали бы один ноль. Точный вызов
(похожесть 1.0 без дефектов) исполняется до плоскости. Картинок три — для вызова с маркером, без маркера и по
строке `tool: <имя>` (ТЗ контракта вызова §2.1, решение владельца 03.11: последняя — без молчания)."""
import dataclasses

EXECUTE = 'execute'
ASK = 'ask'
REMARK = 'remark'
SILENCE = 'silence'
#: Буквы картинки → исход (буквы — как их видит оператор в `settings.toml`).
LETTERS = {'В': EXECUTE, 'П': ASK, 'З': REMARK, 'И': SILENCE}
SILENCE_LETTER = 'И'


class PlaneError(ValueError):
    """Картинка исходов не по форме: пустая, строки разной длины или чужая буква."""


@dataclasses.dataclass(frozen=True)
class Outcome:
    """Исход: вид, лучшее совпадение, совпадения в полосе вопроса (лучшее первым), похожесть и отрыв."""
    kind: str
    best: object
    band: tuple
    similarity: float
    gap: float


class Plane:
    """Сетка исходов; клетка — по двум числам за O(1)."""

    def __init__(self, rows, where):
        rows = tuple(rows)
        if not rows or not rows[0]:
            raise PlaneError(f'{where}: картинка исходов пуста')
        width = len(rows[0])
        for number, row in enumerate(rows, 1):
            if len(row) != width:
                raise PlaneError(f'{where}: строка {number} длиной {len(row)}, а первая — {width}')
            strange = sorted(set(row) - set(LETTERS))
            if strange:
                raise PlaneError(f'{where}: строка {number} — буквы {strange}; допустимы {sorted(LETTERS)}')
        self._rows = rows
        self._width = width

    def at(self, similarity, gap):
        column = min(self._width - 1, max(0, int(similarity * self._width)))
        row = min(len(self._rows) - 1, max(0, int((1.0 - gap) * len(self._rows))))
        return LETTERS[self._rows[row][column]]


def gap_of(matches):
    """Отрыв лучшего от второго в долях лучшего (нет второго — 1; лучший нулевой — 0)."""
    if not matches or matches[0].similarity <= 0.0:
        return 0.0
    second = matches[1].similarity if len(matches) > 1 else 0.0
    return (matches[0].similarity - second) / matches[0].similarity


def decide(matches, plane, ask_band):
    """Совпадения по убыванию похожести (`CallScorer.score`) → `Outcome`. Нет кандидатов — замечание или молчание по
    клетке нулевой похожести; полоса вопроса — тулы с похожестью не ниже `s1 · (1 − ask_band)`."""
    if not matches:
        return Outcome(plane.at(0.0, 0.0), None, (), 0.0, 0.0)
    best = matches[0]
    gap = gap_of(matches)
    if best.similarity >= 1.0 and not best.defects:
        return Outcome(EXECUTE, best, (best,), 1.0, gap)
    floor = best.similarity * (1.0 - ask_band)
    band = tuple(match for match in matches if match.similarity >= floor and match.similarity > 0.0)
    return Outcome(plane.at(best.similarity, gap), best, band, best.similarity, gap)
