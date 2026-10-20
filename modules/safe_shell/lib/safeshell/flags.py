# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор флагов (ТЗ ЧАСТЬ 8).

Что разбирает движок (§8.1):

    -a   -abc   --name   --name=value   --name value   -n value
    --   дальше всё позиционное

⚠ §8.2: флагом считается слово, в котором НИ ОДИН символ не пришёл из
раскрытия. Формулировка посимвольная намеренно - правило "по словам исходной
строки" не отвечает на смешанные случаи вроде `--na$Y`. Поэтому сюда приходят
не строки, а пары "значение + было ли слово целиком литеральным": разбор флагов
идёт ПОСЛЕ раскрытий (§6.1), и без этого признака отличить `--name` от
раскрывшегося `$VAR` уже невозможно.

Иначе получили бы второй вход мимо проверки §5, теперь для флагов.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .declaration import Declaration, Flag
from .lexer import LexError, Pos
from .messages import MessageId


class FlagError(LexError):
    """Отказ разбора флагов. Тексты - в каталоге."""


class HelpRequested(Exception):
    """Запрошена справка по команде.

    ⚠ Не отказ, а обычный исход: команда отвечает на `--help` и завершается
    успешно.

    Приём работал и раньше - как побочное следствие неизвестного флага,
    потому что отказ по §8.4 называет поддержанные. Но случайно: первая же
    команда, объявившая `--help` своим флагом, его бы сломала, и никто бы не
    заметил. Теперь это правило, а не совпадение.

    Форму знает движок, содержание берётся из объявленного при регистрации -
    знания о конкретных командах здесь не заводится (§0.2).
    """

    def __init__(self, declaration: Declaration) -> None:
        self.declaration = declaration
        super().__init__(declaration.name)


@dataclass(frozen=True)
class Argument:
    """Слово после раскрытий.

    literal=True означает, что слово целиком пришло из исходной строки: ни
    одного символа из переменной, подстановки или шаблона.
    """

    value: str
    literal: bool = True


class Written(str):
    """Вид записанного слова: флаг, его значение или позиционный аргумент."""

    FLAG = "flag"
    VALUE = "value"
    PLAIN = "plain"


@dataclass(frozen=True)
class WrittenWord:
    """Одно слово так, как его написали.

    ⚠ Порядок нужен там, где он несёт смысл: у `find` условия образуют
    выражение, и `-name a -o -type d` отличается от `-name a -type d`.
    Разобранные флаги порядка не хранят - и правильно, `sort -r -n` и
    `sort -n -r` одно и то же.
    """

    kind: str
    text: str
    param: str | None = None
    #: Пришло ли слово целиком из исходной строки (§8.2). Ложно, если хоть
    #: один символ появился из переменной, подстановки или шаблона.
    literal: bool = True


@dataclass
class ParsedArguments:
    positional: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    given_forms: set[str] = field(default_factory=set)
    #: Все слова в порядке написания. Есть у КАЖДОЙ команды, всегда.
    written: list[WrittenWord] = field(default_factory=list)


def parse_arguments(
    declaration: Declaration,
    arguments: list[Argument],
    pos: Pos | None = None,
) -> ParsedArguments:
    """Разложить слова на позиционные и флаги согласно объявлению."""
    where = pos or Pos(1, 1)
    result = ParsedArguments()

    for flag in declaration.flags:
        result.options[flag.param] = None if flag.takes_value else False

    i = 0
    passthrough = False
    while i < len(arguments):
        arg = arguments[i]
        i += 1

        if passthrough:
            result.positional.append(arg.value)
            result.written.append(
                WrittenWord(Written.PLAIN, arg.value, literal=arg.literal)
            )
            continue

        # §8.2: собранное из раскрытий флагом не становится, чем бы оно ни
        # выглядело.
        if not arg.literal or not arg.value.startswith("-") or arg.value == "-":
            result.positional.append(arg.value)
            result.written.append(WrittenWord(Written.PLAIN, arg.value))
            continue

        if arg.value == "--":
            passthrough = True
            continue

        # ⚠ `--help` перехватывается ДО разбора флагов, но ПОСЛЕ проверки, не
        # объявила ли его команда сама: своё объявление всегда сильнее общего
        # правила.
        if arg.value == "--help" and declaration.flag_by_form("--help") is None:
            raise HelpRequested(declaration)

        # ⚠ Сокращённая запись числа: `-3` вместо `-n 3` (§8.1).
        #
        # Форму знает движок, СМЫСЛ объявляет команда: без этого пришлось бы
        # завести здесь знание о том, что у `head` есть счёт строк, - а движок
        # про команды не знает по построению (§0.2).
        #
        # Форма не редкость и не диалект: она есть во всех настоящих
        # реализациях, и модель пишет её постоянно - короче на два символа и
        # первой приходит в голову. Отказ на неё срабатывал бы часто и всегда
        # по одной причине: инерция обучения.
        if (
            declaration.numeric_shorthand
            and len(arg.value) > 1
            and arg.value[1:].isdigit()
        ):
            result.options[declaration.numeric_shorthand] = arg.value[1:]
            result.written.append(
                WrittenWord(
                    Written.FLAG, arg.value, declaration.numeric_shorthand
                )
            )
            continue

        if arg.value.startswith("--"):
            i = _long_flag(declaration, arg.value, arguments, i, result, where)
            continue

        i = _short_flags(declaration, arg.value, arguments, i, result, where)

    return result


def _record(
    declaration: Declaration,
    flag: Flag,
    form: str,
    value: Any,
    result: ParsedArguments,
    where: Pos,
    given_value: str | None = None,
    value_literal: bool = True,
) -> None:
    result.written.append(WrittenWord(Written.FLAG, form, flag.param))
    if given_value is not None:
        result.written.append(
            WrittenWord(Written.VALUE, given_value, flag.param, value_literal)
        )
    already = any(f in result.given_forms for f in flag.forms)
    if flag.repeatable:
        # Повторяемый флаг копит значения: `grep -e один -e два` - обычная
        # запись, и отказ на ней был бы верен по правилу и неверен по существу.
        collected = result.options.get(flag.param)
        result.options[flag.param] = (
            [*collected, value] if isinstance(collected, list) else [value]
        )
        result.given_forms.add(form)
        return
    if already:
        raise FlagError(MessageId.FLAG_REPEATED, where, flag=form)
    result.given_forms.add(form)
    result.options[flag.param] = value


def _unknown(declaration: Declaration, form: str, where: Pos) -> FlagError:
    supported = declaration.supported_forms()
    # §8.4: отказ называет поддерживаемые флаги. Знакомое имя команды порождает
    # ожидание полной совместимости, и молчаливое игнорирование хуже отказа.
    listing = ", ".join(supported) if supported else "none"
    return FlagError(
        MessageId.UNKNOWN_FLAG,
        where,
        name=declaration.name,
        flag=form,
        supported=listing,
    )


def _long_flag(
    declaration: Declaration,
    word: str,
    arguments: list[Argument],
    i: int,
    result: ParsedArguments,
    where: Pos,
) -> int:
    if "=" in word:
        form, _, inline = word.partition("=")
    else:
        form, inline = word, None

    flag = declaration.flag_by_form(form)
    if flag is None:
        raise _unknown(declaration, form, where)

    if flag.takes_value:
        if inline is not None:
            _record(declaration, flag, form, inline, result, where, inline)
            return i
        if i >= len(arguments):
            raise FlagError(MessageId.FLAG_NEEDS_VALUE, where, flag=form)
        _record(
            declaration, flag, form, arguments[i].value, result, where,
            arguments[i].value, arguments[i].literal,
        )
        return i + 1

    if inline is not None:
        raise FlagError(
            MessageId.FLAG_TAKES_NO_VALUE, where, flag=form, value=inline
        )
    _record(declaration, flag, form, True, result, where)
    return i


def _short_flags(
    declaration: Declaration,
    word: str,
    arguments: list[Argument],
    i: int,
    result: ParsedArguments,
    where: Pos,
) -> int:
    """Короткие флаги, в том числе склейкой: -abc это -a -b -c (§8.1).

    Флаг со значением внутри склейки забирает остаток слова: -n5 это -n 5.
    """
    # ⚠ Точное совпадение проверяется ДО склейки. Настоящие `find -name` и
    # `find -type` пишутся длинным словом с одним дефисом, и модель напишет их
    # так не задумываясь. Без этой проверки `-type` разобрался бы как склейка
    # `-t -y -p -e` и дал бы отказ на законной строке.
    #
    # Склейке это не мешает: `-abc` идёт по старому пути, пока не объявлен
    # целиком, а объявить `-abc` и одновременно ждать склейки нельзя по смыслу.
    whole = declaration.flag_by_form(word)
    if whole is not None:
        if whole.takes_value:
            if i >= len(arguments):
                raise FlagError(MessageId.FLAG_NEEDS_VALUE, where, flag=word)
            _record(
                declaration, whole, word, arguments[i].value, result, where,
                arguments[i].value, arguments[i].literal,
            )
            return i + 1
        _record(declaration, whole, word, True, result, where)
        return i

    body = word[1:]

    # ⚠ Слово, похожее на ДЛИННЫЙ флаг с одним дефисом, называется целиком.
    #
    # `find … -delete` разбирался как склейка, и отказ говорил «не принимает
    # флаг -d». Агент такого флага не писал: он ищет `-d` в своей строке, не
    # находит и связать одно с другим не может.
    #
    # Признак: тело длиннее символа, и ПЕРВЫЙ символ не объявлен коротким
    # флагом. Настоящую склейку с опечаткой это не задевает - там первый
    # объявлен, и отказ по-прежнему указывает на конкретный символ.
    if len(body) > 1 and declaration.flag_by_form("-" + body[0]) is None:
        raise _unknown(declaration, word, where)

    j = 0
    while j < len(body):
        form = "-" + body[j]
        flag = declaration.flag_by_form(form)
        if flag is None:
            raise _unknown(declaration, form, where)
        j += 1
        if not flag.takes_value:
            _record(declaration, flag, form, True, result, where)
            continue
        rest = body[j:]
        if rest:
            _record(declaration, flag, form, rest, result, where, rest)
            return i
        if i >= len(arguments):
            raise FlagError(MessageId.FLAG_NEEDS_VALUE, where, flag=form)
        _record(
            declaration, flag, form, arguments[i].value, result, where,
            arguments[i].value, arguments[i].literal,
        )
        return i + 1
    return i
