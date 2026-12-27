# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды обработки текста (ТЗ команд §4.1, §4.3).

Все производят ТЕКСТ, даже те, чей результат по смыслу число (§1.1). Объяви
`wc` числом - и `wc -l | grep 4` сломается, а модель напишет это обязательно,
потому что в настоящей оболочке так работает.

`head` и `tail` принимают имена файлов (§2.2), поэтому наследуют общую основу.
`echo` может читать выбранный вход и печатать локально через приёмник прогона.
"""

from __future__ import annotations

from ..declaration import Flag, command, main
from ..executor import CommandFailure
from ..streams import ENCODING

from .messages import CommandMessage

from .base import (
    OutputCommand,
    ReadsFiles,
    counted_from,
    counted_with_sign,
    join_like,
    join_lines,
    text_lines,
    positive_number,
    refuse,
    split_lines,
    to_text,
    whole_number,
)


@command(
    "echo",
    result_codes=(0,),
    description="Write the given words.",
    flags=[
        Flag("--input", param="selected", takes_value=True,
             description="Copy one selected input by position (first is 1), without a newline"),
        Flag("-n", param="no_newline",
             description="Do not add a trailing newline"),
        Flag("-e", param="escapes",
             description="Understand \\n and \\t in the words"),
        Flag("-E", param="no_escapes",
             description="Take \\n and \\t literally (the default)"),
    ],
)
class Echo(OutputCommand):
    @main
    async def run(
        self,
        ctx,
        *words,
        selected: str | None = None,
        no_newline: bool = False,
        escapes: bool = False,
        no_escapes: bool = False,
    ):
        if selected is not None:
            if words or no_newline or escapes or no_escapes:
                raise CommandFailure(1, "Use echo --input N without words or text options.\n")
            position = self.position(selected)
            if ctx.terminal_output:
                await self.transfer(ctx, "input", position=position)
            else:
                from io import BytesIO
                with BytesIO() as data:
                    part = await self.transfer(ctx, "read", position=position, offset=0)
                    size = part["size"]
                    ctx.set_hint(part.get("hint"))
                    while True:
                        chunk = part["data"]
                        data.write(chunk)
                        if data.tell() == size:
                            break
                        if not chunk or data.tell() > size:
                            raise CommandFailure(1, "Incomplete input.\n")
                        part = await self.transfer(ctx, "read", position=position, offset=data.tell())
                    ctx.write(data.getvalue())
            return 0
        text = " ".join(words)
        # `-E` сильнее `-e`, если написали оба, - как в настоящей.
        if escapes and not no_escapes:
            text = _unescape(text)
        # ⚠ Слова приходят из СТРОКИ КОМАНДЫ, то есть текстом, и здесь
        # кодируются в байты. Это не конверсия видов, а стык двух слоёв:
        # строка текстовая по природе, данные байтовые.
        text = text if no_newline else text + "\n"
        if ctx.output_enabled and ctx.terminal_output:
            await self.transfer(ctx, "text", text=text)
        else:
            ctx.write(text)
        return 0


#: Что понимает `echo -e`.
_ECHO_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "\\": "\\",
    "a": "\a", "b": "\b", "f": "\f", "v": "\v", "0": "\0",
}


def _unescape(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text):
            following = text[index + 1]
            if following in _ECHO_ESCAPES:
                out.append(_ECHO_ESCAPES[following])
                index += 2
                continue
        out.append(text[index])
        index += 1
    return "".join(out)


@command(
    "wc",
    result_codes=(0, 1),
    description="Count lines, words and characters.",
    flags=[
        Flag("-l", "--lines", param="lines", description="Count lines only"),
        Flag("-w", "--words", param="words", description="Count words only"),
        Flag("-c", "--bytes", param="chars", description="Count bytes only"),
        Flag("-m", "--chars", param="letters", description="Count characters only"),
        Flag("-L", "--max-line-length", param="longest",
             description="Length of the longest line"),
    ],
)
class Wc(ReadsFiles):
    @main
    async def run(
        self,
        ctx,
        *paths,
        lines: bool = False,
        words: bool = False,
        chars: bool = False,
        letters: bool = False,
        longest: bool = False,
    ):
        # ⚠ Строка на файл плюс итог, как в настоящей. Одно суммарное число по
        # нескольким файлам ломало бы обычную задачу «сколько строк в каждом»:
        # разбивку из него уже не достать, а обходной путь - звать команду по
        # разу на файл, склеивая имя с числом руками.
        sources = await self.input_by_source(ctx, paths)
        rows: list[tuple[str | None, list[int]]] = []
        totals = [0, 0, 0, 0, 0]
        for path, data in sources:
            # ⚠ Строк - это число ПЕРЕНОСОВ, а не кусков текста. Так в
            # настоящей: файл «а\nб» без переноса в конце даёт 1, а не 2.
            #
            # Найдено проверкой на данных неудобной формы - той же, что
            # вскрыла `sort -n`. На файлах с переносом в конце, то есть почти
            # на всех, разницы не видно.
            # ⚠ Всё считается ПО БАЙТАМ, кроме символов.
            #
            # Строк - число байтов перевода; слов - непробельные куски байтов;
            # `-c` - байты. Только `-m` требует расшифровки, потому что символ
            # понятие текстовое: он и декодирует, у себя, одной веткой.
            counts = [
                data.count(b"\n"),
                len(data.split()),
                len(data),
                len(to_text(data)),
                max(
                    (len(to_text(line).expandtabs(8)) for line in split_lines(data)),
                    default=0,
                ),
            ]
            totals = [a + b for a, b in zip(totals, counts)]
            rows.append((path, counts))

        wanted = [
            i
            for i, asked in enumerate((lines, words, chars, letters, longest))
            if asked
        ]
        if not wanted:
            wanted = [0, 1, 2]  # без флагов - строки, слова, байты

        # ⚠ Ширина считается по СУММАРНОМУ РАЗМЕРУ В БАЙТАХ, а не по
        # выводимым числам.
        #
        # Так в настоящей: она берёт максимально ВОЗМОЖНОЕ значение счётчика -
        # число байт, которое не меньше любого другого счётчика, - и по нему
        # выравнивает. Отсюда «   3 три.txt» рядом с «  47 total»: ширина
        # задана размером входа, а не числом 47.
        #
        # Прежнее правило (по максимуму значений) совпадало случайно на
        # мелких файлах и расходилось на всех прочих.
        # ⚠ И только когда файлы НАЗВАНЫ. Из конвейера настоящая печатает
        # число как есть, без ведущих пробелов: `grep x f | wc -l` даёт «5»,
        # а `wc -l f` может дать «  5». Выравнивать нечего - источник один и
        # имени у него нет.
        # Выравнивание включается, когда файлов больше одного ИЛИ счётчиков
        # больше одного; на единственном числе единственного файла его нет.
        именованные = [data for path, data in sources if path]
        всего_байт = sum(len(кусок) for кусок in именованные)
        нужно_ровнять = именованные and (len(rows) > 1 or len(wanted) > 1)
        width = len(str(всего_байт)) if нужно_ровнять and всего_байт else 1

        def row(values: list[int]) -> str:
            return " ".join(f"{values[i]:>{width}}" for i in wanted)

        out: list[str] = []
        for path, counts in rows:
            numbers = row(counts)
            # Имя печатается, когда файл назван, - тоже как в настоящей. При
            # чтении из конвейера имени нет, и `wc -l < файл` даёт чистое
            # число, если оно нужно без имени.
            out.append(f"{numbers} {path}" if path else numbers)
        if len(rows) > 1:
            out.append(row(totals) + " total")

        # Ни одного прочитанного файла - ни одной строки: `wc -l нет.txt`
        # у настоящего печатает только сообщение, без пустой строки.
        ctx.write(text_lines(out) + ("\n" if out else ""))
        return self.итог(0)


@command(
    "head",
    result_codes=(0, 1),
    description="Write the first lines of the input.",
    flags=[
        Flag("-n", "--lines", param="count", takes_value=True,
             description="How many lines"),
        Flag("-c", "--bytes", param="bytes_count", takes_value=True,
             description="How many bytes"),
        Flag("-q", "--quiet", param="quiet",
             description="Never print file name headers"),
        Flag("-v", "--verbose", param="verbose",
             description="Always print file name headers"),
    ],
    # `head -3` наравне с `head -n 3`: форма есть во всех настоящих
    # реализациях, и модель пишет её постоянно.
    numeric_shorthand="count",
)
class Head(ReadsFiles):
    @main
    async def run(
        self,
        ctx,
        *paths,
        count: str | None = None,
        bytes_count: str | None = None,
        quiet: bool = False,
        verbose: bool = False,
    ):
        if bytes_count is not None:
            # ⚠ `-c` считает БАЙТЫ, как в настоящей: на кириллице это вдвое
            # меньше символов. Срез может рассечь символ - настоящая так и
            # делает, и мы не выдумываем поведение лучше.
            how_many, sign = counted_with_sign(bytes_count, "-c")
            pieces = await self.input_by_source(ctx, paths)
            ctx.write(
                _with_headers(
                    [
                        (path, _first_bytes(кусок, how_many, sign))
                        for path, кусок in pieces
                    ],
                    quiet, verbose,
                )
            )
            return self.итог(0)
        if len(paths) > 1 or verbose:
            pieces = await self.input_by_source(ctx, paths)
            how_many, sign = (
                counted_with_sign(count, "-n") if count is not None else (10, "")
            )
            ctx.write(
                _with_headers(
                    [
                        (path, _first_lines(кусок, how_many, sign))
                        for path, кусок in pieces
                    ],
                    quiet, verbose,
                )
            )
            return self.итог(0)
        return await self._single(ctx, paths, count)

    async def _single(self, ctx, paths, count):
        # У `head` плюс ничего не меняет - как и в настоящей: первые N и есть
        # первые N. Разбор общий с `tail`, чтобы форма записи понималась
        # одинаково у обеих.
        how_many, sign = (
            counted_with_sign(count, "-n") if count is not None else (10, "")
        )
        data = await self.input_bytes(ctx, paths)
        ctx.write(_first_lines(data, how_many, sign))
        return self.итог(0)


@command(
    "tail",
    result_codes=(0, 1),
    description="Write the last lines of the input.",
    flags=[
        Flag("-n", "--lines", param="count", takes_value=True,
             description="How many lines; +N starts from line N"),
        Flag("-c", "--bytes", param="bytes_count", takes_value=True,
             description="How many bytes"),
        Flag("-q", "--quiet", param="quiet",
             description="Never print file name headers"),
        Flag("-v", "--verbose", param="verbose",
             description="Always print file name headers"),
    ],
    numeric_shorthand="count",
)
class Tail(ReadsFiles):
    """⚠ `-f` слежения нет: это работа в фоне, которой в конструкции нет."""

    @main
    async def run(
        self,
        ctx,
        *paths,
        count: str | None = None,
        bytes_count: str | None = None,
        quiet: bool = False,
        verbose: bool = False,
    ):
        if bytes_count is not None:
            how_many, from_start = counted_from(bytes_count, "-c")
            pieces = await self.input_by_source(ctx, paths)
            cut = (
                (lambda text: _from_byte(text, how_many)) if from_start
                else (lambda text: _last_bytes(text, how_many))
            )
            ctx.write(
                _with_headers(
                    [(path, cut(кусок)) for path, кусок in pieces], quiet, verbose
                )
            )
            return self.итог(0)

        how_many, from_start = (
            counted_from(count, "-n") if count is not None else (10, False)
        )
        if len(paths) > 1 or verbose:
            pieces = await self.input_by_source(ctx, paths)
            ctx.write(
                _with_headers(
                    [
                        (path, _last_lines(кусок, how_many, from_start))
                        for path, кусок in pieces
                    ],
                    quiet, verbose,
                )
            )
            return self.итог(0)
        data = await self.input_bytes(ctx, paths)
        # ⚠ `+N` - «начиная с N-й строки», а не «последние N».
        ctx.write(_last_lines(data, how_many, from_start))
        return self.итог(0)


@command(
    "sort",
    result_codes=(0, 1, 2),
    negative_codes=(1,),
    description="Sort the input lines.",
    differences=[
        "compares bytes, not the locale collating order",
    ],
    flags=[
        Flag("-r", "--reverse", param="reverse",
             description="Sort in reverse order"),
        Flag("-n", "--numeric-sort", param="numeric",
             description="Compare as numbers"),
        Flag("-u", "--unique", param="unique",
             description="Drop repeated lines"),
        Flag("-f", "--ignore-case", param="fold",
             description="Ignore case when comparing"),
        Flag("-b", "--ignore-leading-blanks", param="ignore_blanks",
             description="Ignore leading spaces"),
        Flag("-k", "--key", param="field", takes_value=True, repeatable=True,
             description="Sort by this field, counting from 1; may be repeated"),
        Flag("-s", "--stable", param="stable",
             description="Keep the original order of equal lines"),
        Flag("-t", "--field-separator", param="separator", takes_value=True,
             description="Field separator, whitespace by default"),
        Flag("-c", "--check", param="check",
             description="Check whether the input is already sorted"),
    ],
)
class Sort(ReadsFiles):
    # У настоящей `sort` отсутствующий файл даёт 2.
    missing_file_code = 2
    # ⚠ И ничего не печатает: читает весь вход до вывода, обрывается на
    # первой беде. В отличие от cat, wc, head, grep.
    всё_или_ничего = True

    @main
    async def run(
        self,
        ctx,
        *paths,
        reverse: bool = False,
        numeric: bool = False,
        unique: bool = False,
        fold: bool = False,
        ignore_blanks: bool = False,
        field: list[str] | str | None = None,
        separator: str | None = None,
        check: bool = False,
        stable: bool = False,
    ):
        data = await self.input_bytes(ctx, paths)
        lines = split_lines(data)

        # ⚠ Ключей может быть НЕСКОЛЬКО: `sort -k2 -k1` сравнивает сперва по
        # второму полю, при равенстве - по первому. Брать только первый ключ
        # значило бы молча терять вторичный порядок.
        ключи = (
            field if isinstance(field, list)
            else [field] if field is not None else []
        )

        def кусок(line: bytes, описание: str) -> bytes:
            """Часть строки по одному описанию ключа: `2`, `2,2` или `1.3`."""
            начало = описание.split(",")[0]
            # ⚠ `-k1.2` - поле и позиция символа В НЁМ, а не два числа.
            номер, _, символ = начало.partition(".")
            number = positive_number(номер, "-k", code=2)
            разделитель = separator.encode(ENCODING) if separator else None
            parts = line.split(разделитель) if разделитель else line.split()
            # ⚠ Отсутствующее поле - ПУСТЫЕ БАЙТЫ, а не пустая строка.
            # Смешение давало сравнение текста с байтами и падение на самой
            # обычной форме `sort -k2 -t,`.
            chosen = parts[number - 1] if 0 < number <= len(parts) else b""
            if символ:
                сдвиг = positive_number(символ, "-k", code=2)
                chosen = chosen[max(0, сдвиг - 1):]
            return chosen

        def piece(line: bytes) -> bytes:
            """Часть строки, по которой сравниваем: вся или первый ключ."""
            chosen = кусок(line, ключи[0]) if ключи else line
            if ignore_blanks:
                chosen = chosen.lstrip()
            if fold:
                # ⚠ Единственная ветка, которой нужна посимвольная работа:
                # регистр - понятие текстовое. Она и декодирует, у себя.
                chosen = to_text(chosen).casefold().encode(ENCODING)
            return chosen

        def все_ключи(line: bytes) -> tuple:
            """Все ключи по порядку - для сравнения при равенстве первого."""
            если_один = piece(line)
            прочие = []
            for описание in ключи[1:]:
                часть = кусок(line, описание)
                if ignore_blanks:
                    часть = часть.lstrip()
                if fold:
                    часть = to_text(часть).casefold().encode(ENCODING)
                прочие.append(_leading_number(часть) if numeric else часть)
            основной = _leading_number(если_один) if numeric else если_один
            return (основной, *прочие)

        # ⚠ Два разных ключа, и это не небрежность.
        #
        # Для ПОРЯДКА при `-n` число - основной ключ, а строка целиком -
        # запасной: настоящая при равных числах падает на лексическое
        # сравнение, а не сохраняет исходный порядок.
        #
        # Для ОТСЕЧЕНИЯ повторов запасного ключа нет: `sort -un` считает
        # «1 первое» и «1 второе» одинаковыми, потому что числа равны.
        # ⚠ Запасной ключ - вся строка целиком, и при `-n`, и без него.
        # Настоящая при равных ключах падает на сравнение строк, а не
        # сохраняет исходный порядок; заметно это только при `-k`, где у
        # разных строк ключи легко совпадают.
        # ⚠ Запасной ключ - вся строка целиком, но `-s` его ОТКЛЮЧАЕТ:
        # стабильная сортировка сохраняет исходный порядок равных, а не
        # пересортировывает их по тексту.
        def order(line: bytes):
            ключ = все_ключи(line)
            if numeric and not ключи:
                ключ = (_leading_number(piece(line)),)
            return ключ if stable else (*ключ, line)
        key = (
            (lambda line: _leading_number(piece(line))) if numeric
            else (lambda line: piece(line))
        )

        if check:
            # ⚠ `-c` ничего не печатает В ВЫВОД, но СООБЩАЕТ о беспорядке в
            # поток ошибок, называя строку: «файл:2: disorder: 81». Без
            # сообщения агент видит только код и не знает, где нарушено.
            keys = [order(line) for line in lines]
            for номер in range(1, len(keys)):
                выше = keys[номер - 1] > keys[номер]
                if выше != reverse and keys[номер - 1] != keys[номер]:
                    откуда = paths[0] if paths else "-"
                    ctx.write_error(
                        f"sort: {откуда}:{номер + 1}: disorder: {lines[номер]}\n"
                    )
                    ctx.write("")
                    return self.итог(1)
            ctx.write("")
            return self.итог(0)
        # ⚠ Без numeric - по кодам символов, а не по языковым правилам:
        # настоящая зависит от настроек языка, и воспроизводить это значило бы
        # завести расхождение между машинами.
        lines = sorted(lines, key=order, reverse=reverse)

        if unique:
            seen: set = set()
            kept = []
            for line in lines:
                mark = key(line)
                if mark not in seen:
                    seen.add(mark)
                    kept.append(line)
            lines = kept

        # ⚠ `sort` НОРМАЛИЗУЕТ: перевод в конце добавляется всегда.
        ctx.write(join_lines(lines) + (b"\n" if lines else b""))
        return self.итог(0)


def _first_bytes(data: bytes, how_many: int, sign: str = "") -> bytes:
    """Первые N байтов, а при минусе - всё, КРОМЕ последних N.

    ⚠ Теперь это просто срез байтов - и никаких замен рассечённого символа.
    Прежде наружу шёл текст, и половину буквы приходилось подменять знаком
    замены; настоящая отдаёт ровно те байты, что вышли из среза, и мы теперь
    тоже.
    """
    if sign == "-":
        return data[:-how_many] if how_many else data
    return data[:how_many]


def _last_bytes(data: bytes, how_many: int) -> bytes:
    if how_many <= 0:
        return b""
    return data[-how_many:]


def _from_byte(data: bytes, position: int) -> bytes:
    return data[max(0, position - 1):]


def _first_lines(data: bytes, how_many: int, sign: str = "") -> bytes:
    """Первые N строк, а при минусе - всё, КРОМЕ последних N."""
    lines = split_lines(data)
    chosen = lines[: -how_many if how_many else None] if sign == "-" else lines[:how_many]
    if sign == "-" and how_many == 0:
        chosen = lines
    return join_like(data, chosen)


def _last_lines(data: bytes, how_many: int, from_start: bool) -> bytes:
    lines = split_lines(data)
    if from_start:
        chosen = lines[max(0, how_many - 1):]
    else:
        chosen = lines[-how_many:] if how_many > 0 else []
    return join_like(data, chosen)


def _with_headers(
    pieces: list[tuple[str | None, bytes]], quiet: bool, verbose: bool
) -> bytes:
    """Заголовки `==> имя <==` при нескольких файлах - как в настоящей.

    `-q` убирает их всегда, `-v` печатает всегда, даже для одного файла.
    """
    if quiet or (len(pieces) < 2 and not verbose):
        return b"".join(кусок for _, кусок in pieces)
    # ⚠ Заголовок - текст (имя файла), содержимое - байты. Заголовок кодируем,
    # склейка байтовая: содержимое может быть любым.
    out: list[bytes] = []
    for index, (path, кусок) in enumerate(pieces):
        if index:
            out.append(b"\n")
        out.append(f"==> {path} <==\n".encode(ENCODING))
        out.append(кусок)
    return b"".join(out)


def _leading_number(line: bytes) -> float:
    """Число в начале строки - ключ для `sort -n`.

    ⚠ Разбирается НАЧАЛО строки, а не строка целиком. Прежде бралось целиком,
    и любая строка вида «81 файл» переставала быть числом - то есть `-n` не
    влиял ни на что, а сортировка всегда оставалась лексической.

    Дефект прожил пять прогонов, потому что лексический порядок совпадает с
    числовым, когда у чисел одинаковая ширина: 27, 18, 9 сортируются верно
    обоими способами. Проявился он на 81, 501, 582.

    Строки без числа считаются нулём, как в настоящей.
    """
    text = to_text(line).lstrip()
    index = 0
    if index < len(text) and text[index] in "+-":
        index += 1
    start = index
    while index < len(text) and text[index].isdigit():
        index += 1
    if index < len(text) and text[index] == "." :
        index += 1
        while index < len(text) and text[index].isdigit():
            index += 1
    if index == start:
        return 0.0
    try:
        return float(text[: index])
    except ValueError:
        return 0.0


@command(
    "uniq",
    result_codes=(0, 1),
    description="Drop repeated neighbouring lines.",
    differences=[
        "`-i` folds case in any alphabet, not only ASCII",
    ],
    flags=[
        Flag("-c", "--count", param="count",
             description="Show how many times each line repeated"),
        Flag("-d", "--repeated", param="repeated_only",
             description="Show only repeated lines"),
        Flag("-u", "--unique", param="once_only",
             description="Show only lines that never repeated"),
        Flag("-i", "--ignore-case", param="fold",
             description="Ignore case when comparing"),
        Flag("-f", "--skip-fields", param="skip_fields", takes_value=True,
             description="Ignore this many leading fields"),
        Flag("-s", "--skip-chars", param="skip_chars", takes_value=True,
             description="Ignore this many leading characters"),
        Flag("-w", "--check-chars", param="width", takes_value=True,
             description="Compare no more than this many characters"),
    ],
)
class Uniq(ReadsFiles):
    """⚠ Имена файлов принимает, как и все, кому это свойственно (§2.2).

    Прежняя версия их не принимала, и это тот самый случай, которого §0.4
    опасается: класс с двумя сторонами проходил проверки, НЕ ДОХОДЯ до
    хостовой стороны, потому что все они шли через конвейер.
    """

    @main
    async def run(
        self,
        ctx,
        *paths,
        count: bool = False,
        repeated_only: bool = False,
        once_only: bool = False,
        fold: bool = False,
        skip_fields: str | None = None,
        skip_chars: str | None = None,
        width: str | None = None,
    ):
        lines = split_lines(await self.input_bytes(ctx, paths))

        def compared(line: bytes) -> bytes:
            """Часть строки, по которой сравниваем соседей."""
            rest = line
            if skip_fields is not None:
                how_many = positive_number(skip_fields, "-f")
                parts = rest.split(None, how_many)
                rest = parts[how_many] if len(parts) > how_many else b""
            if skip_chars is not None:
                rest = rest[positive_number(skip_chars, "-s"):]
            if width is not None:
                rest = rest[: positive_number(width, "-w")]
            # ⚠ Регистр - посимвольная работа: декодируем только под `-i`.
            return to_text(rest).casefold().encode(ENCODING) if fold else rest

        groups: list[tuple[str, int]] = []
        for line in lines:
            if groups and compared(groups[-1][0]) == compared(line):
                groups[-1] = (groups[-1][0], groups[-1][1] + 1)
            else:
                groups.append((line, 1))

        out: list[str] = []
        for line, times in groups:
            if repeated_only and times == 1:
                continue
            if once_only and times > 1:
                continue
            # ⚠ Счётчик - текст, строка - байты: склеиваем на байтовом
            # уровне, потому что данные могут быть любыми.
            out.append(
                f"{times:>7} ".encode(ENCODING) + line if count else line
            )

        ctx.write(join_lines(out) + (b"\n" if out else b""))
        return self.итог(0)


@command(
    "cut",
    result_codes=(0, 1),
    description="Write out selected fields of each line.",
    flags=[
        Flag("-d", "--delimiter", param="delimiter", takes_value=True,
             description="Field separator, tab by default"),
        Flag("-f", "--fields", param="fields", takes_value=True,
             description="Which fields to keep, for example 1 or 1,3 or 2-"),
        Flag("-c", "--characters", param="characters", takes_value=True,
             description="Which characters to keep, same form as -f"),
        Flag("-b", "--bytes", param="bytes_ranges", takes_value=True,
             description="Which bytes to keep, same form as -f"),
        Flag("-s", "--only-delimited", param="only_delimited",
             description="Skip lines that have no separator"),
        Flag("--complement", param="complement",
             description="Keep everything except what was chosen"),
    ],
)
class Cut(ReadsFiles):
    """⚠ Добавлена по счёту, а не по замыслу.

    Четыре прогона из четырёх модель писала её первым ходом и каждый раз
    тратила ход на отказ плюс ход на обход через `sed`. Обход работает, то
    есть по разряду это «сокращает путь», а не «нужное до решения», - и я
    трижды предлагал ждать.

    Но четыре из четырёх - уже не про частоту, а про устойчивое тяготение. А
    вся конструкция затевалась ради того, чтобы то, к чему модель тянется,
    совпадало с тем, что оболочка умеет. Держать отказ там, где тяготение
    доказано, значит спорить с собственным замыслом.
    """

    @main
    async def run(
        self,
        ctx,
        *paths,
        delimiter: str | None = None,
        fields: str | None = None,
        characters: str | None = None,
        bytes_ranges: str | None = None,
        only_delimited: bool = False,
        complement: bool = False,
    ):
        if characters is not None or bytes_ranges is not None:
            chosen = characters if characters is not None else bytes_ranges
            wanted = _field_ranges(chosen)
            data = await self.input_bytes(ctx, paths)
            out: list[str] = []
            for line in split_lines(data):
                numbers = _chosen(wanted, len(line))
                if complement:
                    numbers = [i for i in range(1, len(line) + 1)
                               if i not in set(numbers)]
                # ⚠ Индекс по байтам даёт ЧИСЛО, а не байт: собираем через
                # bytes(), иначе получим склейку чисел. Настоящая `cut -c`
                # тоже режет байты, а не символы.
                out.append(bytes(line[i - 1] for i in numbers))
            # ⚠ `cut` НОРМАЛИЗУЕТ: перевод в конце добавляется всегда, даже
            # если во входе его не было. Проверено на настоящей - в отличие от
            # `head` и `cat`, которые отдают как есть.
            ctx.write(join_lines(out) + (b"\n" if out else b""))
            return self.итог(0)
        if fields is None:
            raise refuse(
                CommandMessage.MISSING_ARGUMENT,
                command="cut",
                what="which fields to keep, for example -f 1",
            )
        # ⚠ Разделитель приходит из СТРОКИ КОМАНДЫ, то есть текстом, а резать
        # надо байты. Кодируем один раз здесь.
        separator = (
            delimiter.encode(ENCODING) if delimiter is not None else b"\t"
        )
        if separator == b"":
            raise refuse(
                CommandMessage.MISSING_ARGUMENT,
                command="cut -d",
                what="a separator character",
            )
        wanted = _field_ranges(fields)
        data = await self.input_bytes(ctx, paths)

        out: list[str] = []
        for line in split_lines(data):
            if separator not in line:
                # Как в настоящей: строка без разделителя отдаётся целиком,
                # а с `-s` пропускается вовсе.
                if not only_delimited:
                    out.append(line)
                continue
            parts = line.split(separator)
            numbers = _chosen(wanted, len(parts))
            if complement:
                numbers = [i for i in range(1, len(parts) + 1)
                           if i not in set(numbers)]
            kept = [parts[i - 1] for i in numbers if 1 <= i <= len(parts)]
            out.append(separator.join(kept))
        # ⚠ `cut` тоже нормализует перевод - проверено на настоящей.
        ctx.write(join_lines(out) + (b"\n" if out else b""))
        return self.итог(0)


def _field_ranges(text: str) -> list[tuple[int, int | None]]:
    """Разобрать `1`, `1,3`, `1-3`, `2-` в перечень промежутков."""
    ranges: list[tuple[int, int | None]] = []
    for piece in text.split(","):
        piece = piece.strip()
        if not piece:
            continue
        if "-" in piece:
            left, _, right = piece.partition("-")
            start = whole_number(left, "-f") if left else 1
            end = whole_number(right, "-f") if right else None
            ranges.append((start, end))
        else:
            number = whole_number(piece, "-f")
            ranges.append((number, number))
    if not ranges:
        raise refuse(
            CommandMessage.MISSING_ARGUMENT,
            command="cut",
            what="which fields to keep, for example -f 1",
        )
    return ranges


def _chosen(ranges: list[tuple[int, int | None]], total: int) -> list[int]:
    """Номера полей по порядку и без повторов - как в настоящей: она отдаёт
    поля в порядке следования, а не в том, как их перечислили."""
    picked: set[int] = set()
    for start, end in ranges:
        stop = total if end is None else min(end, total)
        for number in range(max(1, start), stop + 1):
            picked.add(number)
    return sorted(picked)
