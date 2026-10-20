# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Переходник к безопасному движку регулярных выражений (ТЗ команд §3).

⚠ ЗАГЛУШКИ БОЛЬШЕ НЕТ: за этим файлом стоит настоящий движок `tre`.

Почему переходник остался, хотя движок настоящий. Во-первых, `grep` и `sed` не
должны знать про устройство совпадений и виды ошибок - им нужен ответ
«нашлось / не нашлось / не осилено». Во-вторых, движок не даёт готовых
`findall` и `sub`: они собираются поверх `search`, и собирать их в каждой
команде значило бы дважды написать одно и то же, причём по-разному.

⚠ ЗАПАС ПЕРЕДАЁТСЯ ПЕРВЫМ АРГУМЕНТОМ, и это не оформление, а суть: ресурсная
защита живёт внутри движка, и обойти её, не передав запас, нельзя - вызов
просто не состоится.

⚠ И ЗАПАС - ОДИН НА ВЕСЬ ВЫЗОВ КОМАНДЫ, а не на строку. Свежий запас на каждую
строку означал бы, что `grep` по файлу в тысячу строк получает тысячу запасов:
тяжёлый шаблон прошёл бы весь файл, обрываясь на каждой строке по отдельности и
не обрываясь в сумме. Ровно то, от чего запас и защищает.

Три исхода, и путать их нельзя:

    нашлось          обычный результат
    не нашлось       ТОЖЕ обычный результат
    не осилено       отказ, и повторять его бессмысленно - повтор даст то же
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import tre

#: Запас соразмерен входу, а не постоянен: длинный текст - законная работа, и
#: линейный проход по нему честно требует пропорционально больше шагов.
BUDGET_BASE = 200_000
BUDGET_PER_CHARACTER = 200
#: Верхняя граница на всякий случай, а не рабочая величина.
BUDGET_CEILING = 2_000_000_000


class PatternError(Exception):
    """Шаблон не разбирается. Чинится правкой записи шаблона."""


class BudgetExhausted(Exception):
    """Шаблон не осилен на этих данных.

    ⚠ Это НЕ «совпадений нет». Разница существенна для текста отказа: «нет
    совпадений» - обычный результат, а здесь надо править ШАБЛОН, и повторять
    вызов бессмысленно.
    """


#: Символы, из-за которых шаблон перестаёт быть простым текстом.
_МЕТАСИМВОЛЫ = set("\\^$.[]|()*+?{}")


@dataclass(frozen=True)
class Program:
    pattern: str
    _compiled: object
    #: Текст, если шаблон - обычная строка без метасимволов.
    #:
    #: ⚠ Тогда искать его движком незачем: поиск подстроки делает то же самое
    #: и на порядки быстрее. `grep TODO .` по каталогу с большими файлами
    #: занимал тридцать шесть секунд против тридцати миллисекунд у настоящей -
    #: и почти весь этот поиск был поиском обычного слова.
    #:
    #: Поведение при этом ТО ЖЕ: у простого текста нет ни жадности, ни
    #: обратного отката, ни групп - совпадение однозначно.
    literal: str | None = None


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    text: str
    groups: tuple[str | None, ...]


def escape(text: str) -> str:
    """Сделать из текста шаблон, совпадающий с ним буквально ()."""
    special = set(r"\\^$.[]|()*+?{}")
    return "".join("\\" + ch if ch in special else ch for ch in text)


def make_budget(amount: int = BUDGET_BASE):
    """Один запас на весь вызов команды."""
    return tre.Serotonin(amount)


def budget_for(text_length: int):
    """Запас, соразмерный тому, сколько текста предстоит просмотреть.

    ⚠ Считается ОДИН раз на вызов команды, по всему её входу, а не на строку:
    иначе тяжёлый шаблон обрывался бы на каждой строке по отдельности и не
    обрывался бы в сумме.
    """
    amount = BUDGET_BASE + BUDGET_PER_CHARACTER * max(0, text_length)
    return tre.Serotonin(min(amount, BUDGET_CEILING))


#: Классы POSIX и то, чем они выражаются в движке.
#:
#: ⚠ Движок их не понимает, и разбирал в ПУСТОЕ множество: `[[:alpha:]]` не
#: совпадал ни с чем, включая `a`, `[` и `:`. Ни совпадения, ни отказа - вход
#: возвращался неизменным с нулевым кодом.
#:
#: Это тот же класс дефекта, что `tail -n +2`: правдоподобный вывод вместо
#: ответа. Модель потратила на него пять попыток и на четвёртой перешла к
#: жёсткому счёту пробелов, получив НАПОЛОВИНУ верный результат.
#:
#: А запись эта не изощрённость: `[[:space:]]` - стандарт POSIX, и в `sed` с
#: `grep` она обычна. Модель пишет её потому, что так принято.
_POSIX_CLASSES = {
    "alpha": r"\p{L}",
    "digit": r"\d",
    "alnum": r"\p{L}\p{N}",
    "space": r"\s",
    "upper": r"\p{Lu}",
    "lower": r"\p{Ll}",
    "punct": r"\p{P}",
    "word": r"\w",
    "blank": r" \t",
    "xdigit": r"0-9A-Fa-f",
    "cntrl": r"\p{Cc}",
}


def _expand_posix_classes(pattern: str) -> str:
    """Переписать `[[:имя:]]` в то, что движок понимает.

    ⚠ Только ВНУТРИ класса символов: снаружи `[:` - обычные символы, и
    трогать их нельзя.

    ⚠ Неизвестное имя - ОТКАЗ, а не «оставим как есть». Оставленное как есть
    компилируется и не совпадает ни с чем: `[[:ALPHA:]]` вёл бы себя ровно
    так же, как вёл себя `[[:alpha:]]` до правки. Опечатка в имени класса
    заслуживает отказа, а не молчания.
    """
    out: list[str] = []
    index = 0
    inside_class = False
    while index < len(pattern):
        character = pattern[index]

        if character == "\\" and index + 1 < len(pattern):
            out.append(pattern[index : index + 2])
            index += 2
            continue

        if not inside_class:
            if character == "[":
                inside_class = True
            out.append(character)
            index += 1
            continue

        if pattern.startswith("[:", index):
            closing = pattern.find(":]", index + 2)
            if closing != -1:
                name = pattern[index + 2 : closing]
                if name in _POSIX_CLASSES:
                    out.append(_POSIX_CLASSES[name])
                    index = closing + 2
                    continue
                if name.isalpha():
                    raise PatternError(
                        f"unknown character class [:{name}:]; the supported ones "
                        f"are {', '.join(sorted(_POSIX_CLASSES))}"
                    )
        if character == "]":
            inside_class = False
        out.append(character)
        index += 1
    return "".join(out)


#: Символы, у которых в основных правилах смысл ОБРАТНЫЙ расширенным.
#:
#: ⚠ В основных правилах `(` - обычная скобка, а группа пишется `\(`. В
#: расширенных наоборот. Движок понимает расширенные, а `grep` и `sed` без
#: флага `-E` работают по основным - как настоящие.
_SWAPPED = "(){}|+?"


def to_extended(pattern: str) -> str:
    """Переписать основные правила в расширенные.

    ⚠ Это НЕ угадывание намерения: соответствие однозначное и конечное -
    экранирование у семи символов меняется на обратное, и только у них.

    Зачем вообще. `grep "](http[^)]*)"` - обычный шаблон для ссылок; в
    настоящем он находит их все, а у нас `(` открывала группу, и шаблон
    требовал `]` сразу за которым `http`. Ноль совпадений, без отказа.

    Внутри класса символов не трогается ничего: там `(` и `)` обычные знаки
    в обоих наборах правил.
    """
    out: list[str] = []
    index = 0
    inside_class = False
    while index < len(pattern):
        character = pattern[index]

        if character == "\\" and index + 1 < len(pattern):
            following = pattern[index + 1]
            if not inside_class and following in _SWAPPED:
                # `\(` в основных - группа; в расширенных она без слэша.
                out.append(following)
            else:
                out.append(character + following)
            index += 2
            continue

        if inside_class:
            if character == "]":
                inside_class = False
            out.append(character)
            index += 1
            continue

        if character == "[":
            inside_class = True
            out.append(character)
            index += 1
            continue

        if character in _SWAPPED:
            # `(` в основных - обычная скобка; в расширенных её экранируют.
            out.append("\\" + character)
            index += 1
            continue

        out.append(character)
        index += 1
    return "".join(out)


def compile_pattern(
    budget, pattern: str, ignore_case: bool = False, extended: bool = False
) -> Program:
    try:
        flags = frozenset("i") if ignore_case else frozenset()
        prepared = _expand_posix_classes(pattern)
        if not extended:
            prepared = to_extended(prepared)
        простой = (
            pattern
            if pattern and not (set(pattern) & _МЕТАСИМВОЛЫ) and not ignore_case
            else None
        )
        return Program(
            pattern, tre.compile(budget, prepared, init_flags=flags), простой
        )
    except tre.TyphonError as err:
        raise _translate(err)


def search(budget, program: Program, text: str, pos: int = 0) -> Match | None:
    if program.literal is not None:
        # Быстрый путь для обычного слова: поиск подстроки вместо движка.
        место = text.find(program.literal, pos)
        if место < 0:
            return None
        конец = место + len(program.literal)
        return Match(место, конец, text[место:конец], ())
    try:
        found = tre.search(budget, program._compiled, text, pos)
    except tre.TyphonError as err:
        raise _translate(err)
    return _to_match(found, text)


def find_all(budget, program: Program, text: str) -> list[Match]:
    """Все совпадения в тексте.

    ⚠ Запас приходит СНАРУЖИ и один на весь вызов команды - как и у поиска.
    Свежий запас на строку означал бы, что тяжёлый шаблон обрывается на
    каждой строке по отдельности и не обрывается в сумме.

    Пустое совпадение сдвигает позицию на символ: без этого получился бы
    вечный цикл, а запас сгорел бы с отказом про шаблон, хотя виновата
    была бы не запись.
    """
    found: list[Match] = []
    position = 0
    while position <= len(text):
        match = search(budget, program, text, position)
        if match is None:
            break
        found.append(match)
        position = match.end if match.end > match.start else match.start + 1
    return found


def substitute(
    budget, program: Program, text: str, replacement: str, count: int = 0,
    skip: int = 0,
) -> str:
    """Замена, собранная поверх поиска.

    Готовой замены движок не даёт: в библиотеке-источнике она лежала слоем,
    который тянет за собой интерпретатор языка. Здесь это несколько строк - и
    важно, что они одни на обе команды.
    """
    out: list[str] = []
    position = 0
    done = 0
    seen = 0
    while position <= len(text):
        found = search(budget, program, text, position)
        if found is None:
            break
        out.append(text[position : found.start])
        seen += 1
        if seen <= skip:
            # ⚠ Вхождения до указанного номера пропускаются НЕТРОНУТЫМИ:
            # `s/б/Б/2` меняет второе, а первое обязано остаться как было.
            out.append(found.text)
            position = found.end if found.end > found.start else found.start + 1
            continue
        out.append(_expand(replacement, found))
        done += 1
        if found.end == found.start:
            # Пустое совпадение: без сдвига получился бы вечный цикл, а запас
            # честно сгорел бы - но отказ говорил бы про шаблон, хотя виновата
            # была бы замена.
            if found.start < len(text):
                out.append(text[found.start])
            position = found.start + 1
        else:
            position = found.end
        if count and done >= count:
            break
    out.append(text[position:] if position <= len(text) else "")
    return "".join(out)


#: Что означает обратный слэш В ЗАМЕНЕ.
#:
#: ⚠ Без этого `\n` давал букву «n». Отказа при этом нет, вывод выглядит
#: правдоподобно, а слова оказываются склеены буквой - тихий неверный
#: результат.
#:
#: И замена пробела на перенос - единственный способ разбить строку на слова
#: в нашем составе: без неё целый класс задач не решается вовсе.
_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    "&": "&",
}


def _expand(replacement: str, found: Match) -> str:
    """Подстановка в замену: группы \\1..\\9, & как всё совпадение,
    и служебные символы \\n, \\t, \\r.

    Своя, потому что готовой у движка нет, а поведение должно совпадать
    везде, где замена понадобится.
    """
    out: list[str] = []
    index = 0
    while index < len(replacement):
        character = replacement[index]
        if character == "\\" and index + 1 < len(replacement):
            following = replacement[index + 1]
            if following.isdigit():
                number = int(following)
                if number == 0:
                    out.append(found.text)
                elif number <= len(found.groups):
                    out.append(found.groups[number - 1] or "")
                index += 2
                continue
            out.append(_ESCAPES.get(following, following))
            index += 2
            continue
        if character == "&":
            out.append(found.text)
            index += 1
            continue
        out.append(character)
        index += 1
    return "".join(out)


def _to_match(found, text: str) -> Match | None:
    if found is None:
        return None
    spans, _ = found
    start, end = spans[0], spans[1]
    groups: list[str | None] = []
    for i in range(2, len(spans), 2):
        left, right = spans[i], spans[i + 1]
        groups.append(None if left < 0 or right < 0 else text[left:right])
    return Match(start, end, text[start:end], tuple(groups))


def _translate(err) -> Exception:
    """Развести два вида ошибок движка.

    ⚠ Единственное место, где это делается. Ошибись здесь - и «не осилено»
    поедет к агенту как «шаблон записан неверно», а он станет править запись,
    которая верна.
    """
    if getattr(err, "kind", None) is tre.ErrorKind.BURNOUT:
        return BudgetExhausted(str(err))
    return PatternError(str(err))
