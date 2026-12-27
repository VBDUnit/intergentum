# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды с шаблонами: grep и sed (ТЗ команд §4.2, §4.3).

⚠ Обе обязаны ходить через переходник §3, а не через встроенный в язык движок.
Шаблон приходит из аргумента команды, то есть от модели, и встроенный движок на
нём уязвим к катастрофическому откату. Проверяется чтением импортов (§9.9):
в этом файле имени встроенного движка нет.

⚠ И у обеих два РАЗНЫХ исхода, которые нельзя путать:

    совпадений нет      обычный результат, объявленный код 1
    шаблон не осилен    отказ, ведущий к исправлению ШАБЛОНА

Второй не должен звать повторить: повтор даст то же самое.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..declaration import Flag, command, main
from ..streams import ENCODING

from . import regex
from .base import (
    ReadsFiles,
    positive_number,
    whole_number,
    WritesFiles,
    join_lines,
    looks_binary,
    text_lines,
    refuse,
    require,
    split_lines,
    split_text_lines,
    to_text,
)
from .messages import CommandMessage


def _prepare(
    budget, pattern: str, ignore_case: bool = False, extended: bool = False
) -> regex.Program:
    try:
        return regex.compile_pattern(budget, pattern, ignore_case, extended)
    except regex.PatternError as err:
        raise refuse(CommandMessage.BAD_PATTERN, reason=str(err), code=2)
    except regex.BudgetExhausted:
        raise refuse(CommandMessage.PATTERN_TOO_COSTLY, code=2)


def _all_matches(budget, program: regex.Program, line: str) -> list[str]:
    """Совпавшие куски строки. Запас общий с остальным вызовом.

    ⚠ ПУСТЫЕ совпадения не выводятся: `grep -o 'b*'` печатает только `bb`,
    а не восемь пустых строк перед ним. Пустые строки в выводе ломают счёт
    через `wc -l` - то есть дают неверное число там, где его и считают.
    """
    try:
        return [
            match.text
            for match in regex.find_all(budget, program, line)
            if match.text
        ]
    except regex.BudgetExhausted:
        raise refuse(CommandMessage.PATTERN_TOO_COSTLY, code=2)


def _matches(budget, program: regex.Program, line: str) -> bool:
    """⚠ Запас приходит СНАРУЖИ и один на весь вызов команды.

    Создай его здесь - и `grep` по файлу в тысячу строк получил бы тысячу
    свежих запасов: тяжёлый шаблон прошёл бы весь файл, обрываясь на каждой
    строке по отдельности и не обрываясь в сумме. Ровно то, от чего запас и
    защищает.
    """
    try:
        return regex.search(budget, program, line) is not None
    except regex.BudgetExhausted:
        # Отдельный отказ, а не «не нашёл»: тихое «нет совпадений» на
        # исчерпанном запасе дало бы неверный результат, принятый за верный.
        raise refuse(CommandMessage.PATTERN_TOO_COSTLY, code=2)


@command(
    "grep",
    description="Write the input lines that match a pattern.",
    differences=[
        "patterns are basic, `-E` switches to extended; `-P` is not allowed",
        "recursive search sorts file names",
        "in binary input only the newline byte separates lines",
    ],
    # §6.4 движка: 1 объявлен результатом, а не сбоем. Иначе
    # `grep p f | wc -l` при отсутствии совпадений давал бы отказ вместо
    # честного нуля - на этом спотыкались известные обвязки.
    result_codes=(0, 1, 2),
    negative_codes=(1,),
    flags=[
        Flag("-i", "--ignore-case", param="ignore_case", description="Ignore case"),
        Flag("-n", "--line-number", param="numbered",
             description="Show line numbers"),
        Flag("-v", "--invert-match", param="inverted",
             description="Show lines that do NOT match"),
        Flag("-c", "--count", param="count_only",
             description="Show how many lines matched"),
        Flag("-l", "--files-with-matches", param="names_only",
             description="Show only the names of files that matched"),
        Flag("-L", "--files-without-match", param="names_without",
             description="Show only the names of files that did not match"),
        Flag("-o", "--only-matching", param="matches_only",
             description="Show only the matching part of each line"),
        Flag("-r", "--recursive", param="recursive",
             description="Search inside directories"),
        Flag("-a", "--text", param="as_text",
             description="Treat binary input as text"),
        Flag("-E", "--extended-regexp", param="extended",
             description="Use extended patterns: ( ) | + ? without backslashes"),
        Flag("-F", "--fixed-strings", param="fixed",
             description="Take the pattern literally, not as a pattern"),
        Flag("-w", "--word-regexp", param="whole_words",
             description="Match whole words only"),
        Flag("-x", "--line-regexp", param="whole_lines",
             description="Match whole lines only"),
        Flag("-m", "--max-count", param="limit", takes_value=True,
             description="Stop after this many matching lines per file"),
        Flag("-A", "--after-context", param="after", takes_value=True,
             description="Show this many lines after each match"),
        Flag("-B", "--before-context", param="before", takes_value=True,
             description="Show this many lines before each match"),
        Flag("-C", "--context", param="around", takes_value=True,
             description="Show this many lines around each match"),
        Flag("-q", "--quiet", param="quiet",
             description="Print nothing; the exit code tells whether it matched"),
        Flag("-s", "--no-messages", param="silent",
             description="Say nothing about names that cannot be read"),
        Flag("-H", "--with-filename", param="with_name",
             description="Always show the file name"),
        Flag("-h", "--no-filename", param="without_name",
             description="Never show the file name"),
        Flag("-e", "--regexp", param="pattern_flag", takes_value=True,
             repeatable=True,
             description="The pattern, given as a flag; may be repeated"),
        Flag("-f", "--file", param="pattern_file", takes_value=True,
             description="Read patterns from this file, one per line"),
    ],
)
class Grep(ReadsFiles):
    # §4.0а: у настоящей `grep` отсутствующий файл даёт 2, а не 1.
    missing_file_code = 2

    @main
    async def run(
        self,
        ctx,
        *arguments,
        ignore_case: bool = False,
        numbered: bool = False,
        inverted: bool = False,
        count_only: bool = False,
        names_only: bool = False,
        names_without: bool = False,
        matches_only: bool = False,
        recursive: bool = False,
        as_text: bool = False,
        extended: bool = False,
        fixed: bool = False,
        whole_words: bool = False,
        whole_lines: bool = False,
        limit: str | None = None,
        after: str | None = None,
        before: str | None = None,
        around: str | None = None,
        quiet: bool = False,
        silent: bool = False,
        with_name: bool = False,
        without_name: bool = False,
        pattern_flag: list[str] | None = None,
        pattern_file: str | None = None,
    ):
        patterns, paths = await self._patterns_and_paths(
            ctx, arguments, pattern_flag, pattern_file
        )
        if recursive:
            обход = await self._walk(ctx, paths or ["."])
            paths = обход["files"]
            # ⚠ Как настоящий grep: закрытый каталог - сообщение и дальше,
            # а в конце код 2, даже если что-то нашлось.
            for закрытый in обход["denied"]:
                ctx.write_error(f"grep: {закрытый}: Permission denied\n")
            self._ошибок += len(обход["denied"])
        sources = await self.input_by_source(ctx, tuple(paths), silent)

        # ⚠ Запас соразмерен входу и считается ОДИН раз на вызов: полмегабайта
        # текста - законная работа, а не патология.
        budget = regex.budget_for(sum(len(кусок) for _, кусок in sources))
        programs = [
            _prepare(budget, _shape(one, fixed, whole_words, whole_lines),
                     ignore_case, extended or fixed or whole_words or whole_lines)
            for one in patterns
        ]

        # §4.0а: сколько строк вокруг совпадения показывать.
        lines_after = _count_or(after, around, "-A")
        lines_before = _count_or(before, around, "-B")
        # ⚠ У `-m` минус означает «без предела» - в отличие от прочих
        # числовых флагов, где он отвергается.
        at_most = None
        if limit is not None:
            value = whole_number(limit, "-m")
            at_most = None if value < 0 else value

        # Имя приписывается, когда источников больше одного, - как в
        # настоящей: иначе `grep p f | cut` сломался бы от лишнего поля.
        # `-H` и `-h` перебивают это решение.
        label = with_name or (len(sources) > 1 and not without_name)

        out: list[str] = []
        matched_names: list[str] = []
        unmatched_names: list[str] = []
        found = 0
        matched_lines = 0
        # ⚠ `-c` при нескольких источниках печатает СТРОКУ НА ФАЙЛ с именем,
        # а не одно общее число: `grep -c x a b` даёт «a:5» и «b:0». Одно
        # число скрывало, в каком файле сколько.
        counts_by_file: list[tuple[str | None, int]] = []

        for path, данные in sources:
            # ⚠ Строки режем ПО БАЙТАМ, а сопоставляем по тексту.
            #
            # Печатаем при этом ИСХОДНУЮ байтовую строку, а не расшифровку:
            # иначе двоичное портилось бы на выходе. Сопоставление - место,
            # где текст нужен (шаблон текстовый); вывод - место, где он
            # только повредит.
            lines = split_lines(данные)
            hits = self._hits(budget, programs, lines, inverted, matches_only)
            if at_most is not None:
                hits = hits[:at_most]
            if hits:
                matched_names.append(path or "(standard input)")
            else:
                unmatched_names.append(path or "(standard input)")
            matched_lines += len(hits)
            counts_by_file.append((path, len(hits)))
            found += sum(len(pieces) or 1 for _, pieces in hits)

            # ⚠ На ДВОИЧНОМ настоящая не печатает содержимое, а сообщает,
            # что совпадение есть (§2.3 байтового ТЗ). Это не отказ: конвейер
            # живёт, код обычный.
            #
            # Печатать двоичное вперемешку с текстом бессмысленно: читать это
            # некому, а вывод портится. `-a` возвращает обычное поведение.
            if hits and not as_text and looks_binary(данные) and not matches_only:
                ctx.write_error(
                    f"grep: {path or '(standard input)'}: binary file matches\n"
                )
                continue

            if count_only or names_only or names_without or quiet:
                continue
            out.extend(
                _shown(hits, lines, path, label, numbered,
                       matches_only, lines_before, lines_after)
            )

        if quiet:
            # `-q` ничего не печатает: ответ - только код.
            ctx.write("")
            return self._итог(matched_lines)
        if names_only:
            ctx.write(text_lines(matched_names) + ("\n" if matched_names else ""))
            return self._итог(matched_names)
        if names_without:
            # ⚠ Код у `-L` тот же, что у обычного поиска: ноль, если совпадение
            # нашлось ХОТЬ ГДЕ-ТО. По выводу его не угадать - `-L` печатает
            # файлы БЕЗ совпадений, и «есть вывод» означает обратное «нашлось».
            ctx.write(
                text_lines(unmatched_names) + ("\n" if unmatched_names else "")
            )
            return self._итог(matched_lines)
        if count_only:
            # §1.1: текст, а не число. И считаются СТРОКИ, даже вместе с `-o`.
            if label:
                ctx.write(
                    text_lines([
                        f"{path}:{count}" if path else str(count)
                        for path, count in counts_by_file
                    ])
                    + "\n"
                )
            else:
                ctx.write(f"{matched_lines}\n")
            return self._итог(matched_lines)

        ctx.write(join_lines(out) + (b"\n" if out else b""))
        return self._итог(matched_lines)

    async def _patterns_and_paths(
        self, ctx, arguments, pattern_flag, pattern_file
    ) -> tuple[list[str], list[str]]:
        """Разобрать, где шаблоны, а где имена файлов.

        ⚠ С `-e` или `-f` первый позиционный аргумент - уже ИМЯ ФАЙЛА, а не
        шаблон: шаблон пришёл флагом. Перепутать это - значит молча искать
        имя файла в его же содержимом.
        """
        patterns: list[str] = []
        if pattern_flag:
            patterns.extend(pattern_flag)
        if pattern_file is not None:
            chunks = await self.read_all(ctx, [pattern_file])
            for _, data in chunks:
                # ⚠ Шаблоны - ТЕКСТ: их сопоставляют с текстом. Файл с ними
                # приходит байтами и здесь расшифровывается.
                patterns.extend(
                    to_text(line) for line in split_lines(data) if line
                )
        if patterns:
            return patterns, list(arguments)
        if not arguments:
            raise refuse(
                CommandMessage.MISSING_ARGUMENT, command="grep", what="a pattern"
            )
        return [arguments[0]], list(arguments[1:])

    def _hits(self, budget, programs, lines, inverted, matches_only):
        """Номера подошедших строк и, при `-o`, совпавшие куски.

        ⚠ Строка приходит БАЙТАМИ и расшифровывается ТОЛЬКО ДЛЯ ПОИСКА:
        шаблон текстовый, значит и сопоставлять надо текст. Нерасшифровываемое
        заменяется, а не роняет работу - настоящий `grep` на двоичном не
        отказывает.
        """
        found: list[tuple[int, list[bytes]]] = []
        for number, line in enumerate(lines):
            текст = to_text(line)
            pieces: list[bytes] = []
            if matches_only and not inverted:
                for program in programs:
                    # Совпавшие куски возвращаются БАЙТАМИ: их печатают.
                    pieces.extend(
                        кусок.encode(ENCODING)
                        for кусок in _all_matches(budget, program, текст)
                    )
                if pieces:
                    found.append((number, pieces))
                continue
            matches = any(_matches(budget, program, текст) for program in programs)
            if matches == (not inverted):
                found.append((number, []))
        return found

    def _итог(self, найдено) -> int:
        """Код возврата: 0/1 по находке, но беда с файлом перебивает - как у
        настоящего grep. Счётчик и правило - общие, в базе."""
        return self.итог(0 if найдено else 1)

    async def _walk(self, ctx, roots: list[str]) -> dict:
        """Обход каталогов - работа хостовой стороны, но ТОЛЬКО сам обход.

        §0.3: выбор строк, счёт и склейка остаются в рабочем процессе; наружу
        уходит один вопрос «какие тут файлы».
        """
        return await ctx.channel.call("walk_files", {"roots": list(roots)})

    # ⚠ Пути склеиваются С НАЧАЛОМ ПОИСКА, включая «.»: `grep -r x .` печатает
    # `./файл:строка`, и её вывод прямо подставляют в другие команды.


def _count_or(own: str | None, shared: str | None, flag: str) -> int:
    # ⚠ Отрицательное значение у `-A`, `-B`, `-C` настоящая отвергает с
    # кодом 2, а не молча толкует по-своему.
    if own is not None:
        return positive_number(own, flag, code=2)
    if shared is not None:
        return positive_number(shared, "-C", code=2)
    return 0


def _shape(
    pattern: str, fixed: bool, whole_words: bool, whole_lines: bool
) -> str:
    """Обернуть шаблон так, как просят `-F`, `-w`, `-x`.

    ⚠ `-F` экранирует всё: с ним шаблон - обычный текст, и `a.b` не должен
    совпасть с `axb`.
    """
    shaped = regex.escape(pattern) if fixed else pattern
    if whole_lines:
        return f"^(?:{shaped})$"
    if whole_words:
        return rf"\b(?:{shaped})\b"
    return shaped


def _shown(hits, lines, path, label, numbered, matches_only, before, after):
    """Собрать вывод, включая строки контекста вокруг совпадений.

    ⚠ Приставка (имя файла, номер строки) - ТЕКСТ, сама строка - БАЙТЫ.
    Склейка идёт на байтовом уровне, потому что содержимое может быть любым.
    """
    wanted: dict[int, bool] = {}
    for number, _ in hits:
        for around in range(max(0, number - before), min(len(lines), number + after + 1)):
            wanted.setdefault(around, False)
        wanted[number] = True

    pieces_by_line = {number: pieces for number, pieces in hits}
    out: list[bytes] = []
    previous: int | None = None
    for number in sorted(wanted):
        if (before or after) and previous is not None and number > previous + 1:
            out.append(b"--")
        previous = number
        # Строка контекста отделяется дефисом, совпавшая - двоеточием.
        divider = ":" if wanted[number] else "-"
        prefix = f"{path}{divider}" if label and path else ""
        if numbered:
            prefix += f"{number + 1}{divider}"
        приставка = prefix.encode(ENCODING)
        if matches_only and wanted[number]:
            out.extend(приставка + piece for piece in pieces_by_line[number])
        else:
            out.append(приставка + lines[number])
    return out


@command(
    "sed",
    result_codes=(0, 1, 2),
    description="Change text line by line.",
    differences=[
        "`a`, `i`, `c`, `r`, `w`, `F` and `e` are not allowed",
    ],
    flags=[
        Flag("-i", "--in-place", param="in_place",
             description="Write the result back to the file"),
        Flag("-n", "--quiet", param="quiet",
             description="Print nothing unless asked with p"),
        Flag("-e", "--expression", param="scripts", takes_value=True,
             repeatable=True,
             description="A script, given as a flag; may be repeated"),
        Flag("-E", "-r", "--regexp-extended", param="extended",
             description="Use extended patterns: ( ) | + ? without backslashes"),
    ],
)
class Sed(WritesFiles):
    # У настоящей `sed` отсутствующий файл тоже даёт 2.
    missing_file_code = 2

    """Замена, удаление, печать и перевод символов - по адресам.

    ⚠ ГРАНИЦА, и она проведена намеренно. Есть: адреса (`3`, `2,5`, `$`,
    `/шаблон/`), их отрицание `!`, команды `s d p q y`. Нет: блоков `{ }`,
    ветвлений `b t :метка`, запасного пространства `h H g G x`.

    То, чего нет, - это уже программирование, а не команда: с ветвлениями и
    памятью `sed` становится интерпретатором, и его пришлось бы защищать так
    же, как язык (§0.2 движкового ТЗ).
    """

    @main
    async def run(
        self,
        ctx,
        *arguments,
        in_place: bool = False,
        quiet: bool = False,
        scripts: list[str] | None = None,
        extended: bool = False,
    ):
        # ⚠ С `-e` первый позиционный - уже ИМЯ ФАЙЛА, а не скрипт.
        if scripts:
            texts, paths = list(scripts), list(arguments)
        else:
            if not arguments:
                raise refuse(
                    CommandMessage.MISSING_ARGUMENT,
                    command="sed",
                    what="a script, for example s/pattern/replacement/",
                )
            texts, paths = [arguments[0]], list(arguments[1:])

        if in_place and not paths:
            raise refuse(
                CommandMessage.MISSING_ARGUMENT,
                command="sed -i",
                what="the name of a file to change",
            )

        sources = await self.input_by_source(ctx, tuple(paths))
        budget = regex.budget_for(sum(len(кусок) for _, кусок in sources))
        steps = [
            step for text in texts for step in _parse_script(budget, text, extended)
        ]

        results: list[tuple[str | None, bytes]] = []
        for path, данные in sources:
            try:
                # ⚠ Рабочее пространство `sed` ТЕКСТОВОЕ: замены, адреса и
                # перевод символов посимвольны по природе. Поэтому один раз
                # расшифровываем на входе и один раз кодируем на выходе.
                изменённое = _apply(budget, steps, to_text(данные), quiet)
                results.append((path, изменённое.encode(ENCODING)))
            except regex.BudgetExhausted:
                raise refuse(CommandMessage.PATTERN_TOO_COSTLY, code=2)

        if in_place:
            for path, changed in results:
                await ctx.channel.call(
                    "write_named",
                    {"path": path, "bytes": changed, "append": False},
                )
            ctx.write(b"")
            return self.итог(0)

        ctx.write(b"".join(changed for _, changed in results))
        return self.итог(0)


@dataclass(frozen=True)
class _Step:
    """Один шаг скрипта: что делать и над какими строками."""

    action: str                       # s, d, p, q, y
    first: object = None              # адрес: число, "$" или программа
    last: object = None               # второй адрес диапазона
    negated: bool = False
    program: object = None            # шаблон для s
    replacement: str = ""
    every: bool = False               # флаг g у замены
    printed: bool = False             # флаг p у замены
    which: int = 0                    # номер вхождения: `s/../../2`
    #: Метка для `:метка`, `b метка`, `t метка`.
    label: str = ""
    #: Куда прыгнуть, если адрес блока не подошёл (индекс за концом тела).
    #:
    #: ⚠ Без этого адрес блока не управлял телом: `${x;p}` выполнял `x;p` на
    #: КАЖДОЙ строке, а не только на последней. Развернуть блок в плоский
    #: поток мало - нужен ещё и обход тела.
    jump: int = 0
    #: Шаблон записан пустым (`//`) - подставить последний применённый.
    same_pattern: bool = False
    #: Вложенные шаги для блока `{ ... }`.
    #:
    #: ⚠ Блок - это ГРУППИРОВКА под общим адресом, а не ветвление. Полноту по
    #: Тьюрингу даёт переход по метке (`b`, `t`, `:метка`), а не скобки, и
    #: исключать их было ошибкой границы: `/ERROR/{s/a/b/;p}` - обычная запись,
    #: которая получается сама, если механика полна.
    block: tuple = ()
    table: dict | None = None         # таблица для y


def _parse_script(budget, text: str, extended: bool) -> list["_Step"]:
    """Разобрать скрипт слева направо.

    ⚠ Резать по `;` заранее нельзя: точка с запятой бывает ВНУТРИ команды -
    `s/,/;/g` заменяет запятую на неё же. Прежняя версия гадала по слэшам и
    ломалась молча, отдавая пустой вывод.

    Правильно - читать по одной команде, зная её устройство: где кончается
    `s/../../флаги`, известно точно, и следующий за ней `;` уже разделитель.
    """
    steps: list[_Step] = []
    rest = text.strip()
    while rest:
        step, rest = _take_step(budget, rest, extended)
        steps.append(step)
        rest = rest.lstrip().lstrip(";").lstrip()
    return steps


def _take_step(budget, text: str, extended: bool):
    """Снять один шаг с начала скрипта, вернуть его и остаток."""
    rest = text.lstrip()
    first, rest = _take_address(budget, rest, extended)
    last = None
    if first is not None and rest.startswith(","):
        last, rest = _take_address(budget, rest[1:], extended)

    rest = rest.lstrip()
    negated = rest.startswith("!")
    if negated:
        rest = rest[1:].lstrip()

    if not rest:
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    action = rest[0]

    if action in "sy":
        body, rest = _take_delimited(rest)
        if action == "s":
            (
                pattern, replacement, every, ignore_case, printed, which
            ) = _parse_substitution(body)
            return (
                _Step(
                    "s", first, last, negated,
                    # ⚠ Пустой шаблон компилируется заглушкой: настоящий
                    # подставится при исполнении, потому что «последний
                    # применённый» известен только по ходу работы.
                    _prepare(budget, pattern or "(?!)x", ignore_case, extended),
                    replacement, every, printed, which=which,
                    same_pattern=(pattern == ""),
                ),
                rest,
            )
        return _Step("y", first, last, negated, table=_parse_translation(body)), rest

    if action == "{":
        inner, rest = _take_block(budget, rest[1:], extended)
        return _Step("{", first, last, negated, block=tuple(inner)), rest

    # ⚠ Команды с меткой: `:метка`, `b метка`, `t метка`. Метка тянется до
    # конца строки или до `;` - как в настоящей.
    if action in ":bt":
        хвост = rest[1:]
        метка = ""
        while хвост and хвост[0] not in ";}\n":
            метка += хвост[0]
            хвост = хвост[1:]
        return _Step(action, first, last, negated, label=метка.strip()), хвост

    if action not in "sy:btdDpPqQnNhHgGx={}":
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)

    if action in "dDpPqQnNhHgGx=":
        # ⚠ `q` и `Q` могут нести КОД ВЫХОДА: `sed 2q5` завершает с кодом 5.
        хвост = rest[1:]
        код = ""
        if action in "qQ":
            while хвост and хвост[0].isdigit():
                код += хвост[0]
                хвост = хвост[1:]
        return (
            _Step(action, first, last, negated, which=int(код) if код else 0),
            хвост,
        )
    raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)


def _take_block(budget, text: str, extended: bool):
    """Снять содержимое блока до закрывающей скобки, считая вложенные."""
    шаги = []
    rest = text.lstrip().lstrip(";").lstrip()
    while True:
        if not rest:
            raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
        if rest[0] == "}":
            return шаги, rest[1:]
        шаг, rest = _take_step(budget, rest, extended)
        шаги.append(шаг)
        rest = rest.lstrip().lstrip(";").lstrip()


def _take_delimited(text: str) -> tuple[str, str]:
    """Снять `sХтелоХтелоХфлаги`, где Х - разделитель из самого текста."""
    if len(text) < 2:
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    separator = text[1]
    if separator.isalnum() or separator.isspace():
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    index = 2
    seen = 0
    escaped = False
    while index < len(text) and seen < 2:
        character = text[index]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == separator:
            seen += 1
        index += 1
    if seen < 2:
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    # ⚠ Среди флагов бывают ЦИФРЫ - номер вхождения в `s/../../2`. Обрезав
    # по буквам, мы отсекали число, и форма отвергалась как незнакомая.
    while index < len(text) and text[index].isalnum():
        index += 1
    return text[:index], text[index:]


def _take_address(budget, text: str, extended: bool):
    """Снять адрес с начала: число, `$`, `/шаблон/`, `первая~шаг` или `+N`.

    ⚠ `первая~шаг` и `+N` - записи, которые ПОЛУЧАЮТСЯ из механики адресов,
    а не добавлены как отдельные возможности: `1~2` это «каждая вторая,
    начиная с первой», `2,+1` - «две строки, начиная со второй». Обе идут в
    справочниках приёмов и пишутся не задумываясь.
    """
    rest = text.lstrip()
    if rest.startswith("$"):
        return "$", rest[1:]
    if rest.startswith("+") and rest[1:2].isdigit():
        digits = ""
        rest = rest[1:]
        while rest and rest[0].isdigit():
            digits += rest[0]
            rest = rest[1:]
        return ("+", int(digits)), rest
    if rest and rest[0].isdigit():
        digits = ""
        while rest and rest[0].isdigit():
            digits += rest[0]
            rest = rest[1:]
        if rest.startswith("~") and rest[1:2].isdigit():
            шаг = ""
            rest = rest[1:]
            while rest and rest[0].isdigit():
                шаг += rest[0]
                rest = rest[1:]
            return ("~", int(digits), int(шаг)), rest
        return int(digits), rest
    if rest.startswith("/"):
        closing = _closing_slash(rest)
        if closing == -1:
            raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
        тело = rest[1:closing]
        if тело == "":
            return ТОТ_ЖЕ, rest[closing + 1:]
        return _prepare(budget, тело, False, extended), rest[closing + 1:]
    return None, text


def _closing_slash(text: str) -> int:
    escaped = False
    for index, character in enumerate(text[1:], start=1):
        if escaped:
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if character == "/":
            return index
    return -1


def _parse_translation(script: str) -> dict:
    """`y/абв/где/` - посимвольный перевод."""
    parts = _parts_of(script)
    if len(parts) < 3 or len(parts[0]) != len(parts[1]):
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    return {left: right for left, right in zip(parts[0], parts[1])}


def _parts_of(script: str) -> list[str]:
    """Разрезать `sТЕЛОразделительТЕЛО...` по разделителю из самого текста."""
    if len(script) < 2:
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    separator = script[1]
    if separator.isalnum() or separator.isspace():
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    parts: list[str] = [""]
    escaped = False
    for character in script[2:]:
        if escaped:
            parts[-1] += character if character != separator else separator
            escaped = False
            continue
        if character == "\\":
            escaped = True
            parts[-1] += character
            continue
        if character == separator:
            parts.append("")
            continue
        parts[-1] += character
    return parts


def _parse_substitution(script: str):
    parts = _parts_of(script)
    if len(parts) < 3:
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    pattern, replacement, tail = parts[0], parts[1], parts[2]
    # ⚠ Число среди флагов - НОМЕР вхождения: `s/б/Б/2` меняет второе в
    # строке, `s/б/Б/2g` - со второго и дальше. Это часть формы замены, а не
    # скриптовый язык, и под нашу границу подпадает.
    digits = "".join(c for c in tail if c.isdigit())
    letters = "".join(c for c in tail if not c.isdigit())
    if any(flag not in "gip" for flag in letters):
        raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
    which = int(digits) if digits else 0
    return pattern, replacement, "g" in letters, "i" in letters, "p" in letters, which


def _selects(
    budget, step: _Step, number: int, line: str, total: int,
    внутри: dict | None = None, последняя: bool | None = None,
) -> bool:
    """Подходит ли строка под адрес шага.

    ⚠ Диапазон по ШАБЛОНАМ (`/начало/,/конец/`) требует памяти между
    строками: он открывается на первой совпавшей и закрывается на первой
    совпавшей со вторым шаблоном ПОСЛЕ неё. Без этой памяти диапазон
    вырождался в «всё подряд» - и `sed -n '/a/,/b/p'` печатал весь файл.
    """
    def one(address, line_number: int) -> bool:
        if address is None:
            return True
        if address == "$":
            # ⚠ После `N` номер строки уходит вперёд, поэтому «последняя»
            # определяется отдельно, а не сравнением с общим числом.
            return (
                line_number >= total if последняя is None else последняя
            )
        if isinstance(address, tuple) and address[0] == "~":
            # `первая~шаг`: с шагом ноль - только сама первая строка.
            первая, шаг = address[1], address[2]
            if шаг <= 0:
                return line_number == первая
            return line_number >= первая and (line_number - первая) % шаг == 0
        if isinstance(address, int):
            return line_number == address
        if address is ТОТ_ЖЕ or address == ТОТ_ЖЕ:
            if _последний[0] is None:
                return False
            address = _последний[0]
        _запомнить(address)
        return regex.search(budget, address, line) is not None

    if step.first is None:
        chosen = True
    elif step.last is None:
        chosen = one(step.first, number)
    elif isinstance(step.first, int) and (
        isinstance(step.last, int)
        or step.last == "$"
        or (isinstance(step.last, tuple) and step.last[0] == "+")
    ):
        # Оба края - номера: простой случай, памяти не нужно.
        if step.last == "$":
            stop = total
        elif isinstance(step.last, tuple):
            # `2,+1` - «столько строк ПОСЛЕ начала», а не номер строки.
            stop = step.first + step.last[1]
        else:
            stop = step.last
        chosen = step.first <= number <= stop
    else:
        # Хотя бы один край - шаблон: нужна память о том, открыт ли диапазон.
        ключ = id(step)
        открыт = внутри.get(ключ, False) if внутри is not None else False
        if not открыт:
            chosen = one(step.first, number)
            if chosen and внутри is not None:
                # Закрыться на той же строке диапазон не может: конец ищется
                # начиная со следующей, как в настоящей.
                внутри[ключ] = True
        else:
            chosen = True
            if one(step.last, number) and внутри is not None:
                внутри[ключ] = False
    return not chosen if step.negated else chosen


def _apply(budget, steps: list["_Step"], text: str, quiet: bool) -> str:
    """Исполнить программу как МАШИНУ, а не как список правил на строку.

    ⚠ Это не украшение, а то, из чего берутся приёмы.

    У настоящей sed есть два буфера - рабочее пространство (pattern space) и
    запасное (hold space) - и указатель на команду. Приёмы вроде `1!G;h;$!d`
    (переворот файла) или `$!N;s/\n/ /` (склейка пар) НЕ заложены в неё как
    возможности: они ПОЛУЧАЮТСЯ, потому что механика достаточно общая.

    Пока исполнитель шёл построчно и по правилам, весь этот класс не работал -
    и не заработал бы от добавления флагов, сколько их ни добавляй.

    Что даёт машина:

        пространство может содержать переносы   N, D, P
        второе пространство                      h H g G x
        указатель на команду                     b t :метка
        досрочный конец                          q, Q, с кодом

    ⚠ Ветвления дают ЦИКЛЫ, то есть полноту по Тьюриингу. Ограничены запасом:
    число переходов на один прогон конечно, и при исчерпании работа
    обрывается отказом - тем же способом, каким ограничен движок шаблонов.
    """
    keeps_newline = text.endswith("\n")
    lines = split_text_lines(text)
    total = len(lines)
    out: list[str] = []

    номер = 0                 # индекс следующей строки ввода
    hold = ""                 # запасное пространство
    внутри: dict = {}         # состояние диапазонов по шаблонам
    переходов = 0             # счётчик ветвлений - ограничение цикла
    ПРЕДЕЛ = 100_000 + 1000 * total

    метки = _метки(steps)
    поток = _развернуть(steps)

    while номер < total:
        space = lines[номер]
        номер += 1
        # ⚠ Печать уходит в вывод СРАЗУ, а не копится до конца цикла.
        #
        # Отложенная печать терялась при `d` и `D`: уже напечатанное через `P`
        # пропадало вместе с удалённой строкой. В настоящей sed вывод
        # необратим - что напечатано, то напечатано.
        удалено = False
        конец_работы = False
        код_выхода = 0
        шаг = 0

        while шаг < len(поток):
            step = поток[шаг]
            шаг += 1

            if step.action == ":":
                continue
            последняя = номер >= total
            if not _selects(budget, step, номер, space, total, внутри, последняя):
                if step.action == "{":
                    шаг = step.jump
                continue
            if step.action == "{":
                continue

            if step.action == "s":
                до = space
                # ⚠ Пустой шаблон `//` означает «тот же, что применялся
                # последним». Разрешается ЗДЕСЬ, а не при разборе: какой
                # шаблон был последним, известно только по ходу работы.
                программа = (
                    _последний[0] if step.same_pattern and _последний[0]
                    else step.program
                )
                space = regex.substitute(
                    budget, программа, space, step.replacement,
                    0 if step.every else 1,
                    skip=max(0, step.which - 1) if step.which else 0,
                )
                _запомнить(программа)
                if step.printed and space != до:
                    out.append(space)
                if space != до:
                    внутри["замена"] = True
            elif step.action == "d":
                удалено = True
                break
            elif step.action == "D":
                # ⚠ Удалить до первого переноса и НАЧАТЬ ЗАНОВО, не читая
                # новой строки. На этом держатся приёмы со скользящим окном.
                if "\n" in space:
                    space = space.split("\n", 1)[1]
                    шаг = 0
                    continue
                удалено = True
                break
            elif step.action == "p":
                out.append(space)
            elif step.action == "P":
                out.append(space.split("\n", 1)[0])
            elif step.action == "=":
                out.append(str(номер))
            elif step.action == "n":
                # Напечатать (если не тихо) и взять следующую строку.
                if not quiet:
                    out.append(space)
                if номер >= total:
                    удалено = True
                    break
                space = lines[номер]
                номер += 1
            elif step.action == "N":
                # Дочитать следующую строку в то же пространство.
                if номер >= total:
                    # GNU без --posix печатает накопленное и завершает.
                    break
                space = space + "\n" + lines[номер]
                номер += 1
            elif step.action == "h":
                hold = space
            elif step.action == "H":
                hold = hold + "\n" + space
            elif step.action == "g":
                space = hold
            elif step.action == "G":
                space = space + "\n" + hold
            elif step.action == "x":
                space, hold = hold, space
            elif step.action == "y":
                space = "".join(step.table.get(ch, ch) for ch in space)
            elif step.action in ("b", "t"):
                if step.action == "t":
                    if not внутри.pop("замена", False):
                        continue
                переходов += 1
                if переходов > ПРЕДЕЛ:
                    raise refuse(CommandMessage.SCRIPT_TOO_LONG, code=2)
                if not step.label:
                    break
                if step.label not in метки:
                    raise refuse(CommandMessage.SED_ONLY_SUBSTITUTION, code=2)
                шаг = метки[step.label]
            elif step.action in ("q", "Q"):
                конец_работы = True
                код_выхода = step.which
                if step.action == "q" and not удалено and not quiet:
                    out.append(space)
                space = None
                break

        if not удалено and not quiet and space is not None:
            out.append(space)
        if конец_работы:
            if код_выхода:
                raise CommandFailure(
                    код_выхода,
                    "",
                    kind="sed_quit",
                )
            break

    return "\n".join(out) + ("\n" if out and keeps_newline else "")


def _развернуть(steps: list["_Step"]) -> list["_Step"]:
    """Разложить блоки в плоский поток, проставив прыжки через тело.

    ⚠ Плоский поток нужен, чтобы указатель на команду мог прыгать по меткам:
    вложенная структура с переходами не сочетается. Но адрес блока обязан
    управлять телом - иначе `${x;p}` выполняется на каждой строке.
    """
    поток: list[_Step] = []
    for step in steps:
        if step.action == "{":
            место = len(поток)
            поток.append(step)
            поток.extend(_развернуть(list(step.block)))
            # теперь известно, где кончается тело
            поток[место] = replace(step, jump=len(поток))
        else:
            поток.append(step)
    return поток


def _метки(steps: list["_Step"]) -> dict:
    """Где какая метка в плоском потоке."""
    поток = _развернуть(steps)
    return {
        step.label: индекс
        for индекс, step in enumerate(поток)
        if step.action == ":" and step.label
    }


#: Последний применённый шаблон - для записи `//`.
_последний: list = [None]

#: Маркер «тот же шаблон, что применялся последним».
#:
#: ⚠ Нужен и в АДРЕСЕ, не только в замене: `//D` из приёма реверса символов
#: означает «пока строка ещё совпадает с тем же, что искали выше». Пустой
#: шаблон, скомпилированный буквально, совпадал бы со всем - то есть менял
#: смысл приёма на противоположный.
ТОТ_ЖЕ = "//"


def _запомнить(program) -> None:
    _последний[0] = program
