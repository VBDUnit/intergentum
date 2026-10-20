# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог сообщений команд (ТЗ команд §0.5).

Отдельный от движкового: движок про команды не знает по построению, и складывать
их тексты вместе значило бы нарушить это первым же файлом.

Правила письма те же и адресованы нам, а не только каталогу движка:

  - не выдавать природу: для модели это оболочка Linux с запретами, а не
    «наша команда» и не «упрощённая версия»;
  - не вкладывать данные: ни содержимого файлов, ни того, что пришло извне;
  - называть исходное и целевое: «замени X на Y», а не «нужен Y»;
  - давать следующий шаг;
  - по-английски.

⚠ Проверка каждого текста: прочитать и спросить, что из него следует делать.
Ответ «попробовать ещё раз» — переписать.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class CommandMessage(str, Enum):
    # --- имена и пути ------------------------------------------------------
    NO_SUCH_NAME = "no_such_name"
    NOT_A_DIRECTORY = "not_a_directory"
    IS_A_DIRECTORY = "is_a_directory"
    NAME_EXISTS = "name_exists"
    PARENT_MISSING = "parent_missing"

    # --- аргументы ---------------------------------------------------------
    MISSING_ARGUMENT = "missing_argument"
    TOO_MANY_ARGUMENTS = "too_many_arguments"
    NOT_A_NUMBER = "not_a_number"

    # --- страховки (§5.2) --------------------------------------------------
    REFUSE_ROOT = "refuse_root"
    REFUSE_EMPTY_TARGET = "refuse_empty_target"
    REFUSE_SAME_PLACE = "refuse_same_place"
    NEEDS_RECURSIVE = "needs_recursive"

    # --- узкие формы -------------------------------------------------------
    SED_ONLY_SUBSTITUTION = "sed_only_substitution"
    BAD_FIND_EXPRESSION = "bad_find_expression"
    UNBALANCED_FIND_BRACKETS = "unbalanced_find_brackets"
    BAD_PATTERN = "bad_pattern"
    SCRIPT_TOO_LONG = "script_too_long"
    PATTERN_TOO_COSTLY = "pattern_too_costly"


@dataclass(frozen=True)
class Text:
    template: str


CATALOG: dict[CommandMessage, Text] = {
    CommandMessage.NO_SUCH_NAME: Text(
        "There is no `{name}` here. Check the name, or run `ls` in this "
        "location to see what is there."
    ),
    CommandMessage.NOT_A_DIRECTORY: Text(
        "`{name}` is a file, not a directory. Drop the trailing part of the "
        "path, or point at a directory instead."
    ),
    # ⚠ Не предлагать здесь -r: у читающих команд его нет, и совет был бы
    # невыполним - провал проверки §0.5. Для команд, у которых -r есть,
    # существует отдельный текст NEEDS_RECURSIVE.
    CommandMessage.IS_A_DIRECTORY: Text(
        "`{name}` is a directory, not a file. Name a file inside it, or run "
        "`ls {name}` to see what it holds."
    ),
    CommandMessage.NAME_EXISTS: Text(
        "`{name}` already exists here. Choose another name, or remove the "
        "existing one first."
    ),
    CommandMessage.PARENT_MISSING: Text(
        "The directory that would hold `{name}` does not exist. Create it "
        "first, or add -p to create the missing directories along the way."
    ),
    CommandMessage.MISSING_ARGUMENT: Text(
        "`{command}` needs {what}. Add it after the command name."
    ),
    CommandMessage.TOO_MANY_ARGUMENTS: Text(
        "`{command}` takes {expected}, but {given} were given. Remove the "
        "extra ones, or run the command once per item."
    ),
    CommandMessage.NOT_A_NUMBER: Text(
        "The value {value} given to {flag} is not a whole number. Replace it "
        "with a number, for example {flag} 10."
    ),
    # §5.2: страховки ставятся там, где законное использование практически не
    # встречается. Каждый текст обязан вести к тому, что человек хотел.
    CommandMessage.REFUSE_ROOT: Text(
        "`{command}` will not act on the whole location at once. Name the "
        "files or directories to act on instead."
    ),
    CommandMessage.REFUSE_EMPTY_TARGET: Text(
        "`{command}` needs a name to act on. Add the name after the command."
    ),
    CommandMessage.REFUSE_SAME_PLACE: Text(
        "The source and the destination are the same name. Change one of them, "
        "or drop the command if nothing needs to move."
    ),
    CommandMessage.NEEDS_RECURSIVE: Text(
        "`{name}` is a directory. Add -r to act on it and everything inside."
    ),
    # ⚠ Вторая половина текста добавлена после испытания: отказ был верным, но
    # никуда не вёл. Модель писала `sed "1d; s/,.*//"`, чтобы отбросить
    # заголовок, читала «пиши замену» - а замена этого не умеет. Обход она
    # нашла сама, с четвёртой попытки.
    #
    # Обе подсказки выполнимы: без этого совет был бы хуже отсутствующего.
    CommandMessage.BAD_FIND_EXPRESSION: Text(
        "`{word}` is not something `find` can test. Use -name, -iname, -path, "
        "-type, -size, -empty, -newer, -maxdepth or -mindepth, joined with "
        "-o for «or», -not for «not», and quoted brackets \"(\" \")\" for "
        "grouping."
    ),
    CommandMessage.UNBALANCED_FIND_BRACKETS: Text(
        "A bracket in this expression is never closed. Add the matching "
        "\")\" — and write brackets in quotes, as \"(\" and \")\"."
    ),
    CommandMessage.SED_ONLY_SUBSTITUTION: Text(
        "That script cannot be read. Commands: s substitute, d delete, "
        "p print, n next line, N append next line, D delete first line of the "
        "space, P print first line of the space, h H g G x for the hold space, "
        "y transliterate, = print line number, q quit, b t : for branching — "
        # ⚠ Фигурные скобки удвоены: текст проходит через подстановку
        # значений, и одиночная скобка принимается за место для параметра.
        # Отказ падал с ошибкой ровно там, где должен был объяснять.
        "each optionally after an address like 3, 2,5, $, /pattern/, 1~2 or "
        "2,+3, with ! to invert it and {{ }} to group."
    ),
    # ⚠ Ветвления дают циклы. Предел на число переходов - та же защита, что
    # у шаблонов: работа обрывается отказом, а не висит.
    CommandMessage.SCRIPT_TOO_LONG: Text(
        "This script keeps jumping without finishing. Add a condition that "
        "ends the loop, or rewrite it without branching."
    ),
    CommandMessage.BAD_PATTERN: Text(
        "The pattern cannot be read: {reason}. Fix the pattern, or quote it so "
        "that its special characters reach the command unchanged."
    ),
    # ⚠ Отдельный текст, а не «ничего не найдено». Тихое «не нашёл» на
    # исчерпанном запасе дало бы неверный результат, который примут за верный.
    #
    # ⚠ И текст не винит ЧТО-ТО ОДНО. Прежний начинался с «шаблон слишком
    # дорог» - а упереться можно и простейшим шаблоном на большом файле, и
    # тогда агент пойдёт упрощать то, что упрощать некуда. Причина всегда в
    # паре «шаблон и объём», и оба пути названы как равные.
    CommandMessage.PATTERN_TOO_COSTLY: Text(
        "Matching this pattern against this much input ran past the limit. "
        "Either simplify the pattern, or narrow the input first with head, "
        "grep or cut."
    ),
}


def render(message: CommandMessage, **params: object) -> str:
    return CATALOG[message].template.format(**params)
