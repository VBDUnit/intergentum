# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команда `find` (ТЗ команд §4.0а).

⚠ У `find` то, что выглядит флагами, на самом деле ЯЗЫК ВЫРАЖЕНИЙ.

У всех прочих команд флаги независимы: `sort -r -n` - два переключателя, и
порядок неважен. Здесь иначе:

    find . -name "*.log" -o -name "*.tmp"        имя .log ИЛИ имя .tmp
    find . -type f -size +1M                     файл И больше мегабайта
    find . \\( -name a -o -name b \\) -type f       скобки меняют порядок
    find . -not -name "*.txt"                    отрицание следующего условия

Между условиями по умолчанию подразумевается «И». Значит `-o`, `-a`, `-not` и
скобки нельзя разложить по словарю параметров: `-name a -o -type d` стало бы
неотличимо от `-name a -type d`, а это разные вопросы с разными ответами.

⚠ Но особого договора с оболочкой у неё НЕТ. Флаги она объявляет как все, и
движок проверяет их как у всех - неизвестное условие даёт обычный отказ со
списком поддержанных. А порядок берётся из `ctx.written`, который есть у
каждой команды.

Разбор идёт обычным рекурсивным спуском по приоритетам:

    выражение   := И-цепочка ( -o И-цепочка )*
    И-цепочка   := единица ( [-a] единица )*
    единица     := -not единица | ( выражение ) | проверка

⚠ Скобки пишутся В КАВЫЧКАХ: `find . "(" -name a -o -name b ")" -type f`.
Форма `\\(` из настоящей оболочки здесь не работает - обратный слэш перед
скобкой не экранирует её (§2.3 движкового ТЗ), а голая скобка блокируется как
группировка команд. Это названо в отказе, а не оставлено на догадку.
"""

from __future__ import annotations

import fnmatch
import posixpath
from dataclasses import dataclass
from typing import Any, Callable

from ..declaration import Flag, command, host, main

from .base import Access, ReadsFiles, refuse, text_lines, whole_number
from .messages import CommandMessage

#: Множители размера, как их понимает `-size`.
SIZE_UNITS = {"c": 1, "b": 512, "k": 1024, "M": 1024**2, "G": 1024**3}

#: Проверки, которые берут значение следующим словом.
WITH_VALUE = frozenset({
    "-name", "-iname", "-path", "-ipath", "-type", "-size",
    "-maxdepth", "-mindepth", "-newer", "-regex",
})

#: Проверки без значения.
WITHOUT_VALUE = frozenset({"-empty", "-print", "-readable", "-writable"})

#: Слова БЕЗ ведущего дефиса, которые всё же начинают выражение.
#:
#: ⚠ Для движка они обычные слова: он различает флаги по дефису, а эти
#: пишутся иначе. Каждое такое слово надо назвать здесь явно - иначе оно
#: молча уедет в места поиска.
STARTS_EXPRESSION = frozenset({"!", "(", ")"})


@dataclass(frozen=True)
class Item:
    """Одно найденное имя со всем, что о нём известно."""

    path: str
    directory: bool
    size: int
    modified: float
    entries: int
    depth: int


#: Условие: получает найденное, отвечает «подходит ли».
Test = Callable[[Item], bool]


class Expression:
    """Разобранное выражение отбора."""

    def __init__(self, check: Test, max_depth: int | None, min_depth: int | None):
        self.check = check
        self.max_depth = max_depth
        self.min_depth = min_depth


class _Parser:
    """Рекурсивный спуск по словам выражения.

    Ошибки формулируются здесь же и ведут к исправлению: назвать
    поддержанные проверки полезнее, чем сказать «не понял».
    """

    def __init__(self, words: list[str], since: float | None):
        self.words = words
        self.at = 0
        self.since = since
        self.max_depth: int | None = None
        self.min_depth: int | None = None

    # -- чтение слов -------------------------------------------------------

    def peek(self) -> str | None:
        return self.words[self.at] if self.at < len(self.words) else None

    def take(self) -> str:
        word = self.words[self.at]
        self.at += 1
        return word

    def value_for(self, name: str) -> str:
        if self.at >= len(self.words):
            raise refuse(
                CommandMessage.MISSING_ARGUMENT,
                command=f"find {name}",
                what="a value right after it",
                code=2,
            )
        return self.take()

    # -- грамматика --------------------------------------------------------

    def parse(self) -> Test:
        # ⚠ Пустое выражение - законное и САМОЕ ЧАСТОЕ: `find .` печатает всё.
        # Прежде оно шло в parse_test, где слов уже не было, и отказ выходил
        # с пустым именем в кавычках - на самой ходовой форме команды.
        #
        # Пропущено потому, что проверки строились ОТ ФЛАГОВ, а «ни одного
        # флага» - не флаг, и в перебор оно не попало.
        if self.peek() is None:
            return lambda item: True
        check = self.parse_or()
        if self.peek() is not None:
            raise refuse(
                CommandMessage.BAD_FIND_EXPRESSION, word=self.peek(), code=2
            )
        return check

    def parse_or(self) -> Test:
        left = self.parse_and()
        while self.peek() in ("-o", "-or"):
            self.take()
            right = self.parse_and()
            left = _either(left, right)
        return left

    def parse_and(self) -> Test:
        left = self.parse_unit()
        while True:
            word = self.peek()
            if word in ("-a", "-and"):
                self.take()
                left = _both(left, self.parse_unit())
                continue
            # ⚠ Соседство без связки означает «И» - это и есть умолчание
            # настоящей: `-type f -size +1M` без всякого `-a`.
            if word is None or word in ("-o", "-or", ")"):
                return left
            left = _both(left, self.parse_unit())

    def parse_unit(self) -> Test:
        word = self.peek()
        if word in ("-not", "!"):
            self.take()
            inner = self.parse_unit()
            return lambda item: not inner(item)
        if word == "(":
            self.take()
            inside = self.parse_or()
            if self.peek() != ")":
                raise refuse(CommandMessage.UNBALANCED_FIND_BRACKETS, code=2)
            self.take()
            return inside
        return self.parse_test()

    def parse_test(self) -> Test:
        word = self.peek()
        if word is None:
            raise refuse(CommandMessage.BAD_FIND_EXPRESSION, word="", code=2)
        if word not in WITH_VALUE and word not in WITHOUT_VALUE:
            raise refuse(CommandMessage.BAD_FIND_EXPRESSION, word=word, code=2)
        self.take()

        if word in ("-maxdepth", "-mindepth"):
            # ⚠ Глубина - не условие, а ограничение обхода: настоящая тоже
            # обходится с ней особо, и внутри `-o` она бессмысленна.
            depth = whole_number(self.value_for(word), word)
            if word == "-maxdepth":
                self.max_depth = depth
            else:
                self.min_depth = depth
            return lambda item: True

        if word in ("-name", "-iname"):
            pattern = self.value_for(word)
            if word == "-iname":
                folded = pattern.casefold()
                return lambda item: fnmatch.fnmatchcase(
                    posixpath.basename(item.path).casefold(), folded
                )
            return lambda item: fnmatch.fnmatchcase(
                posixpath.basename(item.path), pattern
            )

        if word in ("-path", "-ipath"):
            pattern = self.value_for(word)
            if word == "-ipath":
                folded = pattern.casefold()
                return lambda item: fnmatch.fnmatchcase(item.path.casefold(), folded)
            return lambda item: fnmatch.fnmatchcase(item.path, pattern)

        if word == "-type":
            kind = self.value_for(word)
            if kind not in ("f", "d"):
                raise refuse(
                    CommandMessage.MISSING_ARGUMENT,
                    command="find -type",
                    what="either f for files or d for directories",
                    code=2,
                )
            return (
                (lambda item: item.directory) if kind == "d"
                else (lambda item: not item.directory)
            )

        if word == "-size":
            condition = self.value_for(word)
            # ⚠ Неизвестный размер (закрытое имя) не совпадает ни с чем:
            # выдуманный ноль совпал бы с `-size -1k`.
            return lambda item: item.size is not None and _size_matches(condition, item.size)

        if word == "-newer":
            if self.at < len(self.words):
                self.take()  # имя образца уже превращено в время снаружи
            since = self.since
            return lambda item: (since is not None and item.modified is not None
                                 and item.modified > since)

        if word == "-empty":
            return lambda item: (
                item.entries == 0 if item.directory else item.size == 0
                # (None - неизвестно - не равно нулю: закрытое не «пусто»)
            )

        # -print и прочее без значения ничего не отбирает.
        return lambda item: True


def _both(left: Test, right: Test) -> Test:
    return lambda item: left(item) and right(item)


def _either(left: Test, right: Test) -> Test:
    return lambda item: left(item) or right(item)


def _size_matches(condition: str, size: int) -> bool:
    """`+10k` больше десяти килобайт, `-1M` меньше мегабайта, `5c` ровно пять.

    ⚠ Сравниваются ЕДИНИЦЫ, округлённые ВВЕРХ, а не байты: файл в пять байт -
    это одна единица «килобайт», и `-size -1k` его не находит. Так в
    настоящей, и без округления результат расходился бы на всех мелких файлах.
    """
    text = condition.strip()
    sign = ""
    if text and text[0] in "+-":
        sign, text = text[0], text[1:]
    unit = 512
    if text and text[-1] in SIZE_UNITS:
        unit = SIZE_UNITS[text[-1]]
        text = text[:-1]
    if not text.isdigit():
        raise refuse(
            CommandMessage.NOT_A_NUMBER, value=condition, flag="-size", code=2
        )
    wanted = int(text)
    units = -(-size // unit)
    if sign == "+":
        return units > wanted
    if sign == "-":
        return units < wanted
    return units == wanted


@command(
    "find",
    result_codes=(0, 1),
    description="Find files by name, kind, size or time.",
    differences=[
        "`-exec` and `-delete` are not allowed",
        "output is sorted by name",
        'brackets are written quoted: "(" and ")"',
    ],
    flags=[
        Flag("-name", param="name", takes_value=True, repeatable=True,
             description="Match names against a pattern"),
        Flag("-iname", param="iname", takes_value=True, repeatable=True,
             description="Match names ignoring case"),
        Flag("-path", param="path", takes_value=True, repeatable=True,
             description="Match the whole path against a pattern"),
        Flag("-ipath", param="ipath", takes_value=True, repeatable=True,
             description="Match the whole path ignoring case"),
        Flag("-type", param="kind", takes_value=True, repeatable=True,
             description="Keep only files (f) or directories (d)"),
        Flag("-size", param="size", takes_value=True, repeatable=True,
             description="By size, for example +10k or -1M"),
        Flag("-newer", param="newer", takes_value=True, repeatable=True,
             description="Changed more recently than this name"),
        Flag("-maxdepth", param="max_depth", takes_value=True,
             description="Do not look deeper than this"),
        Flag("-mindepth", param="min_depth", takes_value=True,
             description="Do not show anything shallower than this"),
        Flag("-empty", param="empty", repeatable=True,
             description="Only empty files and directories"),
        Flag("-print", param="printed", repeatable=True,
             description="Print what was found (the default)"),
        Flag("-not", param="negated", repeatable=True,
             description="Invert the condition that follows"),
        Flag("-o", "-or", param="any_of", repeatable=True,
             description="Match either side, not both"),
        Flag("-a", "-and", param="all_of", repeatable=True,
             description="Match both sides (the default between conditions)"),
    ],
)
class Find(ReadsFiles):
    """⚠ `-exec` и `-delete` не берутся, и по разным причинам.

    `-exec` запускает программы, а такого действия в конструкции нет вовсе
    (§0.2 движкового ТЗ) - это следствие устройства.

    `-delete` удаляет мимо `rm`, минуя его страховки. Удаление найденного
    делается подстановкой: `rm $(find . -name "*.tmp")`.
    """

    @main
    async def run(self, ctx, *roots, **conditions):
        # ⚠ Флаги разобраны движком - он же и отказал бы на неизвестном
        # условии. Отсюда берётся только ПОРЯДОК, которого в разобранном виде
        # быть не может: `ctx.written` есть у каждой команды, и особого
        # договора для этой не заводится.
        #
        # Места поиска - позиционные слова ДО первого условия, как в
        # настоящей. Всё, что после, - часть выражения.
        #
        # ⚠ Выражение начинают не только флаги: скобки и `!` пишутся БЕЗ
        # ведущего дефиса, и для движка они обычные слова. Пропусти хоть одно
        # из них - и оно молча уедет в места поиска, а условие пропадёт.
        # Именно так и вышло с `!`: `find . ! -name "*.txt"` отдавал то, что
        # ПОДХОДИТ под шаблон, вместо того что не подходит.
        expression_words: list[str] = []
        places: list[str] = []
        started = False
        for word in ctx.written:
            if word.kind != "plain" or word.text in STARTS_EXPRESSION:
                started = True
            if started:
                expression_words.append(word.text)
            else:
                places.append(word.text)
        roots = tuple(places)

        # ⚠ Отдельной защиты от посторонних слов внутри выражения ЗДЕСЬ НЕТ, и
        # это проверено мутацией: разборщик ниже отказывает на них сам, а
        # вторая проверка того же была бы мёртвым кодом. Мутация показала
        # именно это - я написал её, а тесты не заметили, когда её убрали.

        # `-newer` сравнивает со временем образца: узнаём его заодно с обходом.
        sample = _sample_for_newer(expression_words)
        answer = await ctx.channel.call(
            "walk_all", {"roots": roots or ["."], "newer": sample}
        )
        # ⚠ Ответ - явный словарь. Прежде время образца ехало последним
        # элементом списка и снималось по месту - скрытая договорённость.
        since = answer["since"]
        # Как настоящий find: закрытый каталог - сообщение и дальше, код 1.
        for закрытый in answer["denied"]:
            ctx.write_error(f"find: '{закрытый}': Permission denied\n")

        parser = _Parser(expression_words, since)
        check = parser.parse()

        # ⚠ Отбор целиком в рабочем процессе: доступ наружу для него не нужен,
        # значит его место здесь (§0.3).
        found: list[str] = []
        for raw in answer["items"]:
            item = Item(
                raw["path"], raw["directory"], raw["size"],
                raw["modified"], raw["entries"], raw["depth"],
            )
            if parser.max_depth is not None and item.depth > parser.max_depth:
                continue
            if parser.min_depth is not None and item.depth < parser.min_depth:
                continue
            if check(item):
                found.append(item.path)

        # ⚠ Порядок ОТСОРТИРОВАН, и это намеренное расхождение с настоящей.
        #
        # Она выдаёт в порядке файловой системы - а он зависит от истории
        # каталога и разнится между машинами. Наш одинаков всегда, и на этом
        # стоят эталоны испытаний и всякая проверка, где сравнивают вывод.
        #
        # Состав при этом совпадает: расходится только порядок.
        #
        # ⚠ Пути - ТЕКСТ: они приходят из строки команды и в неё же
        # возвращаются подстановкой. Кодируются один раз при отдаче.
        ctx.write(text_lines(sorted(found)) + ("\n" if found else ""))
        # ⚠ `find` возвращает НОЛЬ, даже не найдя ничего - в отличие от `grep`.
        # Ненулевой код означает у неё ошибку обхода, а не пустой результат.
        #
        # С единицей ломались связки: `find … || echo нет` срабатывало всегда,
        # и агент получал ложное «не нашлось» на успешном поиске.
        #
        # Закрытый каталог по пути - это и есть ошибка обхода: код 1.
        return 1 if answer["denied"] else 0

    @host("walk_all")
    async def walk_all(self, access: Access, data: dict) -> Any:
        """Обход вглубь. Ответ - явный словарь: найденное, время образца для
        `-newer` и каталоги, в которые войти не дали.

        ⚠ Закрытый каталог сам НАХОДИТСЯ - имя видно из родителя, как у
        настоящего find, - но внутрь не входим: сообщение и дальше. Прежде
        обход падал целиком на первом же закрытом. Место, которое агент
        назвал сам, - обычный отказ.

        ⚠ Листинг - один раз на каталог: прежде звался дважды, для счёта и
        для обхода.
        """
        found = []
        закрытые: list[str] = []
        корни = list(data["roots"])
        pending = [(place, 0) for place in корни]
        while pending:
            current, depth = pending.pop(0)
            details = access.info(current)
            if details is None:
                continue
            имена = None
            if details.get("directory"):
                try:
                    имена = access.listing(current)
                except PermissionError:
                    if current in корни:
                        raise
                    закрытые.append(current)
            found.append({
                "path": current,
                "directory": bool(details.get("directory")),
                # ⚠ Неизвестно - None, а не выдуманный ноль.
                "size": details.get("size"),
                "modified": details.get("modified"),
                "entries": len(имена) if имена is not None else None,
                "depth": depth,
            })
            for name in имена or ():
                # ⚠ Путь склеивается С НАЧАЛОМ ПОИСКА, включая «.»:
                # настоящая печатает `./имя`, и её вывод прямо
                # подставляют в другие команды.
                child = f"{current.rstrip('/')}/{name}"
                pending.append((child, depth + 1))
        since = None
        if data.get("newer"):
            about = access.info(data["newer"])
            since = about.get("modified") if about else None
        return {"items": found, "since": since, "denied": закрытые}


def _sample_for_newer(words: list[str]) -> str | None:
    for index, word in enumerate(words):
        if word == "-newer" and index + 1 < len(words):
            return words[index + 1]
    return None
