# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раскрытия (ТЗ §2.4-§2.7).

Порядок взят из оболочки целиком, и следствия оттуда же:

    1. переменные
    2. подстановка результата команды
    3. разбиение на слова
    4. раскрытие шаблонов

Из этого следует, что результат подстановки ПОТОМ ЕЩЁ И ГЛОББИТСЯ, а внутри
двойных кавычек переменные подставляются, но разбиения и глоббинга нет.

⚠ В позиции имени команды не выполняется НИЧЕГО (§2.5). Этот модуль туда не
зовут вовсе - имя берётся из разбора как есть.

Происхождение символов прослеживается до конца: слово, в котором хоть один
символ пришёл из раскрытия, помечается literal=False и флагом стать уже не
может (§8.2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .flags import Argument
from .lexer import LexError, Literal, Pos, Segment, Substitution, Token, Variable
from .messages import MessageId


class ExpansionError(LexError):
    """Отказ раскрытия. Кода завершения не имеет (§6.5)."""


@dataclass
class _Piece:
    """Кусок будущего слова с признаком, подлежит ли он разбиению и глоббингу."""

    text: str
    splittable: bool
    from_expansion: bool


@dataclass
class _Draft:
    pieces: list[_Piece] = field(default_factory=list)

    def add(self, text: str, splittable: bool, from_expansion: bool) -> None:
        self.pieces.append(_Piece(text, splittable, from_expansion))

    @property
    def empty(self) -> bool:
        return not self.pieces


# Функции, которые раскрытие получает извне. Движок сам никуда не ходит (§0.2):
# подстановку исполняет исполнитель, шаблоны раскрывает служебная команда.
RunSubstitution = Callable[[list[Token]], Awaitable[str]]
ListNames = Callable[[str], Awaitable[list[str]]]


async def expand_word(
    token: Token,
    variables: dict[str, str],
    run_substitution: RunSubstitution,
    list_names: ListNames | None,
    exit_code: int,
) -> list[Argument]:
    """Раскрыть одно слово в ноль или больше аргументов."""
    draft = _Draft()
    await _expand_segments(
        token.segments, draft, variables, run_substitution, exit_code
    )

    if draft.empty:
        # Пустое слово остаётся пустым аргументом: `cmd ""` передаёт пустую
        # строку, и это не то же самое, что не передать ничего.
        if token.segments:
            return [Argument("", literal=True)]
        return []

    fields = _split_into_fields(draft)
    results: list[Argument] = []
    for pieces in fields:
        text = "".join(p.text for p in pieces)
        literal = not any(p.from_expansion for p in pieces)
        globbable = any(
            p.splittable and _has_glob(p.text) for p in pieces
        )
        if globbable:
            matches = await _expand_pattern(text, list_names, token.pos)
            if matches is None:
                # Совпадений нет - слово остаётся собой, как в оболочке.
                results.append(Argument(text, literal=literal))
            else:
                results.extend(Argument(m, literal=False) for m in matches)
        else:
            results.append(Argument(text, literal=literal))
    return results


async def _expand_segments(
    segments: list[Segment],
    draft: _Draft,
    variables: dict[str, str],
    run_substitution: RunSubstitution,
    exit_code: int,
) -> None:
    for seg in segments:
        if isinstance(seg, Literal):
            # Закавыченное разбиению и глоббингу не подлежит, но из исходной
            # строки оно всё же пришло - значит флагом быть может.
            draft.add(seg.text, splittable=not seg.quoted, from_expansion=False)
        elif isinstance(seg, Variable):
            value = _variable_value(seg, variables, exit_code)
            draft.add(
                value,
                splittable=not seg.in_double_quotes,
                from_expansion=True,
            )
        elif isinstance(seg, Substitution):
            text = await run_substitution(seg.tokens)
            draft.add(
                text,
                splittable=not seg.in_double_quotes,
                from_expansion=True,
            )


def _variable_value(
    seg: Variable, variables: dict[str, str], exit_code: int
) -> str:
    if seg.name == "?":
        return str(exit_code)
    if seg.name in variables:
        return variables[seg.name]
    reference = "${" + seg.name + "}" if seg.braced else "$" + seg.name
    raise ExpansionError(
        MessageId.UNDEFINED_VARIABLE, seg.pos, reference=reference, name=seg.name
    )


def _split_into_fields(draft: _Draft) -> list[list[_Piece]]:
    """Разбиение на слова по пробельным символам (§2.4).

    Тонкостей с настраиваемыми разделителями не воспроизводим. Разбиваются
    только куски, помеченные splittable: закавыченное и пришедшее из
    подстановки внутри кавычек остаётся целым.
    """
    fields: list[list[_Piece]] = [[]]
    for piece in draft.pieces:
        if not piece.splittable:
            fields[-1].append(piece)
            continue
        parts = piece.text.split()
        if piece.text and not piece.text.strip():
            # Кусок из одних пробелов: границу он даёт, содержимого нет.
            if fields[-1]:
                fields.append([])
            continue
        leading = piece.text[:1].isspace() if piece.text else False
        trailing = piece.text[-1:].isspace() if piece.text else False
        for index, part in enumerate(parts):
            if (index == 0 and leading and fields[-1]) or index > 0:
                fields.append([])
            fields[-1].append(
                _Piece(part, splittable=True, from_expansion=piece.from_expansion)
            )
        if trailing and fields[-1]:
            fields.append([])
    return [f for f in fields if f]


async def expand_assignment_value(
    segments: list[Segment],
    variables: dict[str, str],
    run_substitution: RunSubstitution,
    exit_code: int,
) -> str:
    """Правая часть присваивания (§2.9).

    ⚠ Она НЕ разбивается на слова и НЕ глоббится - проходит только подстановку.
    Иначе `X=$(команда)` перестал бы быть присваиванием, стоило команде вернуть
    два слова, а `X=*.txt` превратился бы в имя файла.
    """
    draft = _Draft()
    await _expand_segments(segments, draft, variables, run_substitution, exit_code)
    return "".join(piece.text for piece in draft.pieces)


def _has_glob(text: str) -> bool:
    return "*" in text or "?" in text


async def _expand_pattern(
    pattern: str, list_names: ListNames | None, pos: Pos
) -> list[str] | None:
    """Раскрыть шаблон через служебную команду перечисления (§2.6, §3.14).

    Движок сам ничего не перечисляет: он передаёт образец как есть, а
    сравнение и регистр - дело хранилища, за которое отвечает команда.

    ⚠ Совпадений нет - шаблон остаётся ЛИТЕРАЛОМ, как в настоящей оболочке.
    Возвращается None, и слово идёт дальше нераскрытым.

    Прежняя редакция ТЗ требовала здесь отказа, и он был отменён по разбору:
    отказ должен был чинить ловушку с `grep a*b файл`, где шаблон поиска
    подменяется именем файла, - но подмена происходит, КОГДА СОВПАДЕНИЕ ЕСТЬ,
    и там отказ не срабатывал вовсе. То есть ломалось работающее, а сломанное
    не чинилось.
    """
    if list_names is None:
        # §3.14: служебная команда не зарегистрирована - соответствующий
        # синтаксис отказывает, а движок продолжает работать. Это другое:
        # механизма нет вовсе, а не "нет совпадений".
        raise ExpansionError(MessageId.NO_LISTER, pos, pattern=pattern)
    matches = await list_names(pattern)
    if not matches:
        return None
    return sorted(matches)
