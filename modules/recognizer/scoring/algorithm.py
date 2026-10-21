# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Алгоритм оценки вызова (ТЗ 2.3 §2.6, решение архитектора 20.10): похожесть разобранного вызова на каждый тул.

Похожесть на тул — насколько вызов совпадает с правильным вызовом этого тула: произведение множителей за всё, что
пришлось поправить, — починки разбора (общие для всех тулов) и сопоставление с тулом (имя, имена аргументов,
обязательные на месте, нет чужих). Сравнивается весь вызов, не одно имя; точный вызов — частный случай, ровно 1.0.

Базовый класс задаёт вход и выход; наследник — способ сопоставления. В фазе 2 наследник один — `FastCallScorer`:
быстрые приёмы под типовые косяки моделей (буква в имени дешевле чужого слова, `file_path` вместо `path` дешевле
аргумента, которого у тула нет). Тулы-кандидаты подаёт вызывающий (только доступные агенту — машина прав)."""
import dataclasses

from modules.recognizer.detector.model import (ARG_MISSING, ARG_POSITIONAL, ARG_RENAMED_EDIT, ARG_RENAMED_TOKENS,
                                               ARG_UNKNOWN, DEFECT_KINDS, NAME_FAR, NAME_NORMALIZED, NAME_TOKENS,
                                               NAME_TYPO, Defect)
from modules.recognizer.detector.normalize import unglue
from modules.recognizer.detector.pycall import POSITIONAL
from modules.recognizer.scoring import names


@dataclasses.dataclass(frozen=True)
class Match:
    """Похожесть вызова на один тул: тул, похожесть 0..1, дефекты сопоставления (сырьё замечания), аргументы,
    разложенные по именам схемы тула (восстановленный вызов в правильном виде)."""
    tool: str
    similarity: float
    defects: tuple
    arguments: tuple


class PenaltyTableError(ValueError):
    """Таблица штрафов `[detector.penalties]` не по форме: назван не каждый вид дефекта, чужой вид или множитель вне
    0..1. Модуль с такой таблицей не грузится — умолчаний в коде нет."""


class CallScorer:
    """Алгоритм оценки вызова: `score(call, candidates)` → совпадения по убыванию похожести (при равенстве — по имени
    тула: на одном входе исход один). `candidates` — сведения тулов (`name`, `aliases`, `arguments` с `name` и
    `optional`)."""

    def __init__(self, penalties):
        missing = sorted(set(DEFECT_KINDS) - set(penalties))
        unknown = sorted(set(penalties) - set(DEFECT_KINDS))
        if missing or unknown:
            raise PenaltyTableError(f'[detector.penalties]: нет видов {missing}, чужие виды {unknown}')
        bad = sorted(kind for kind, value in penalties.items()
                     if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1)
        if bad:
            raise PenaltyTableError(f'[detector.penalties]: множитель вне 0..1 у {bad}')
        self._penalties = dict(penalties)

    def penalty(self, kind):
        return self._penalties[kind]

    def parse_factor(self, defects):
        """Множитель починок разбора — общий для всех тулов."""
        factor = 1.0
        for defect in defects:
            factor *= self.penalty(defect.kind)
        return factor

    def score(self, call, candidates):
        base = self.parse_factor(call.defects)
        matches = [self.match(call, tool, base) for tool in candidates]
        matches.sort(key=lambda item: (-item.similarity, item.tool))
        return tuple(matches)

    def match(self, call, tool, base):
        raise NotImplementedError


class FastCallScorer(CallScorer):
    """Быстрое сопоставление: имя — точно / безопасная нормализация / одна буква / слова / расстояние правки;
    аргументы — точно / нормализация / слова / опечатка / позиционные по схеме; нет обязательного — штраф, чужой —
    штраф."""

    def match(self, call, tool, base):
        defects = []
        factor = base * self._name_factor(call.name, tool, defects)
        written = call.arguments
        if call.glue is not None:
            written, glued = unglue(written, [argument.name for argument in tool.arguments], call.glue)
            for defect in glued:
                defects.append(defect)
                factor *= self.penalty(defect.kind)
        arguments, arg_factor = self._arguments(written, tool.arguments, defects)
        return Match(tool.name, factor * arg_factor, tuple(defects), arguments)

    # --- имя ---

    def _name_factor(self, written, tool, defects):
        spellings = (tool.name,) + tuple(tool.aliases)
        if written in spellings:
            return 1.0
        normal = names.normalize(written)
        if normal in {names.normalize(spelling) for spelling in spellings}:
            defects.append(Defect(NAME_NORMALIZED, written))
            return self.penalty(NAME_NORMALIZED)
        best = None
        for spelling in spellings:
            target = names.normalize(spelling)
            if one_edit(normal, target):
                return self._defect(defects, NAME_TYPO, written)
            if _tokens_close(names.tokens(written), names.tokens(spelling)):
                best = best or NAME_TOKENS
        if best is not None:
            return self._defect(defects, best, written)
        ratio = max(_ratio(normal, names.normalize(spelling)) for spelling in spellings)
        defects.append(Defect(NAME_FAR, written))
        return self.penalty(NAME_FAR) * ratio * ratio

    def _defect(self, defects, kind, detail):
        defects.append(Defect(kind, detail))
        return self.penalty(kind)

    # --- аргументы ---

    def _arguments(self, written, schema, defects):
        names_in_schema = [argument.name for argument in schema]
        taken = {}
        factor = 1.0
        positional = []
        rest = []
        for key, value in written:
            if key.startswith(POSITIONAL) and key[len(POSITIONAL):].isdigit():
                positional.append((int(key[len(POSITIONAL):]), value))
            else:
                rest.append((key, value))
        for key, value in rest:
            target, kind = self._argument_name(key, names_in_schema, taken)
            if target is None:
                factor *= self._defect(defects, ARG_UNKNOWN, key)
                continue
            if kind is not None:
                factor *= self._defect(defects, kind, key)
            taken[target] = value
        free = [name for name in names_in_schema if name not in taken]
        for index, value in sorted(positional):
            if index >= len(free):
                factor *= self._defect(defects, ARG_UNKNOWN, f'{POSITIONAL}{index}')
                continue
            factor *= self._defect(defects, ARG_POSITIONAL, free[index])
            taken[free[index]] = value
        for argument in schema:
            if not argument.optional and argument.name not in taken:
                factor *= self._defect(defects, ARG_MISSING, argument.name)
        ordered = tuple((name, taken[name]) for name in names_in_schema if name in taken)
        return ordered, factor

    def _argument_name(self, key, schema_names, taken):
        """Имя аргумента схемы для написанного ключа и вид починки (`None` — точно или безопасная нормализация)."""
        free = [name for name in schema_names if name not in taken]
        if key in free:
            return key, None
        normal = names.normalize(key)
        for name in free:
            if names.normalize(name) == normal:
                return name, None
        written_tokens = set(names.tokens(key))
        for name in free:
            tokens = set(names.tokens(name))
            if tokens and written_tokens and (tokens <= written_tokens or written_tokens <= tokens):
                return name, ARG_RENAMED_TOKENS
        for name in free:
            if one_edit(normal, names.normalize(name)):
                return name, ARG_RENAMED_EDIT
        return None, None


# --- помощники имён (без расстояния по всему тексту: только два коротких имени) ---

def one_edit(left, right):
    """Ровно одна правка: буква пропущена, лишняя, заменена или две соседние переставлены."""
    if left == right:
        return False
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        diff = [i for i in range(len(left)) if left[i] != right[i]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and left[diff[0]] == right[diff[1]] \
            and left[diff[1]] == right[diff[0]]
    short, long = (left, right) if len(left) < len(right) else (right, left)
    i = 0
    while i < len(short) and short[i] == long[i]:
        i += 1
    return short[i:] == long[i + 1:]


def _tokens_close(left, right):
    """Те же слова в другом порядке либо ровно одно слово из многих другое."""
    if not left or not right:
        return False
    if sorted(left) == sorted(right):
        return True
    if len(left) == len(right) and len(left) > 1:
        return sum(1 for a, b in zip(left, right) if a != b) == 1
    return False


def _ratio(left, right):
    """Доля совпадения по расстоянию правки: 1 − d / длина большего (0..1)."""
    longest = max(len(left), len(right))
    if not longest:
        return 1.0
    return max(0.0, 1.0 - levenshtein(left, right) / longest)


def levenshtein(left, right):
    """Расстояние правки двух коротких имён (одна строка таблицы в памяти)."""
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]
