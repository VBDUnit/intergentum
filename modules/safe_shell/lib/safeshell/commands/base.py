# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая основа команд (ТЗ команд §2.3; ТЗ байтового потока §2).

⚠ ВСЁ ЗДЕСЬ РАБОТАЕТ С БАЙТАМИ.

Это не упрощение, а факт: разбиение на строки - байтовая операция, строки
разделяет БАЙТ перевода. Значит без всякого декодирования работают `cat`,
`head`, `tail`, `wc`, `sort`, `uniq`, `cut`, `ls`, `find` и прочие. `wc -l`
считает байты перевода, `sort` сравнивает байты, `head -n` режет по байтам
перевода - ровно то, что делают настоящие, и потому совпадение получается
даром.

Декодирует не команда, а ВЕТКА внутри неё, и только когда включён флаг,
которому нужна посимвольная работа: `grep -i`, `sort -f`, `uniq -i`. Без
такого флага команда работает по байтам и на двоичном не спотыкается.

⚠ И на недекодируемых байтах команда НЕ ОТКАЗЫВАЕТ. Настоящий `grep` на
двоичном файле говорит, что файл двоичный, и не печатает содержимое, - но
конвейер не рушит. Наши обязаны так же.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..declaration import declaration_of, host
from ..executor import CommandFailure
from ..streams import ENCODING

from .messages import CommandMessage, render


class Access(Protocol):
    """Что команды просят у хостовой стороны.

    ⚠ Держится узким намеренно: это граница с инфраструктурой вызывающего, и
    всё, что здесь появится, ему придётся реализовать.
    """

    def read(self, path: str, offset: int = 0, size: int | None = None) -> bytes:
        """Прочитать имя целиком или порцию с позиции.

        ⚠ Порция нужна не для красоты: без неё чтение большого файла стоило
        O(n²) - файл читался целиком на каждую порцию.
        """

    def write(self, path: str, data: bytes, append: bool = False) -> None:
        ...

    def listing(self, path: str) -> list[str]:
        ...

    def info(self, path: str) -> dict | None:
        """Сведения об имени: есть ли оно, файл или каталог, размер, время.

        None означает, что имени нет - отдельного исключения для такого
        обычного случая заводить незачем.
        """

    def make_directory(self, path: str, parents: bool = False) -> None:
        ...

    def move(self, source: str, destination: str) -> None:
        ...

    def copy(self, source: str, destination: str, recursive: bool = False) -> None:
        ...

    def remove(self, path: str, recursive: bool = False) -> None:
        ...


# --- отказы ---------------------------------------------------------------


def refuse(message: CommandMessage, code: int = 1, **params: object) -> CommandFailure:
    """Собрать отказ команды.

    Код по умолчанию 1: команда отработала и сообщила о неудаче. Это не сбой -
    сбой означал бы, что она не смогла отработать вовсе.
    """
    return CommandFailure(code, render(message, **params), reason=message.value)


def whole_number(value: Any, flag: str) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        raise refuse(CommandMessage.NOT_A_NUMBER, value=value, flag=flag)


def positive_number(value: Any, flag: str, code: int = 1) -> int:
    """Число, которое обязано быть неотрицательным.

    ⚠ Настоящие утилиты на отрицательном ОТКАЗЫВАЮТ - каждая со своим кодом:
    `uniq` даёт 1, `sort` и `grep` дают 2.
    """
    number = whole_number(value, flag)
    if number < 0:
        raise refuse(CommandMessage.NOT_A_NUMBER, value=value, flag=flag, code=code)
    return number


def counted_with_sign(value: Any, flag: str) -> tuple[int, str]:
    """Разобрать число ВМЕСТЕ СО ЗНАКОМ, вернув сам знак.

    ⚠ Знаков три, и все три значат разное:

        head -n 2     первые две
        head -n -2    всё, КРОМЕ последних двух
        tail -n 2     последние две
        tail -n +2    начиная со второй
    """
    text = str(value).strip()
    sign = text[0] if text and text[0] in "+-" else ""
    if sign:
        text = text[1:]
    if not text.isdigit():
        raise refuse(CommandMessage.NOT_A_NUMBER, value=value, flag=flag)
    return int(text), sign


def counted_from(value: Any, flag: str) -> tuple[int, bool]:
    """Число и признак «считать от начала» - для `tail -n +N`."""
    number, sign = counted_with_sign(value, flag)
    return number, sign == "+"


def require(value: Any, command: str, what: str) -> Any:
    if value in (None, "", ()):
        raise refuse(CommandMessage.MISSING_ARGUMENT, command=command, what=what)
    return value


# --- байты и строки -------------------------------------------------------


def split_lines(data: bytes) -> list[bytes]:
    """Разбить байты на строки по БАЙТУ перевода.

    ⚠ Пустой вход даёт пустой список, а не список из одной пустой строки:
    иначе `echo -n "" | wc -l` соврал бы.
    """
    if not data:
        return []
    cut = data.split(b"\n")
    return cut[:-1] if data.endswith(b"\n") else cut


def split_text_lines(text: str) -> list[str]:
    """Разбить ТЕКСТ на строки - для тех, кто работает посимвольно.

    ⚠ Близнец байтового `split_lines`, и разделение осознанное: `sed` держит
    рабочее пространство текстом, потому что замены и перевод символов
    посимвольны по природе. Прочие команды режут байты и текста не касаются.
    """
    if not text:
        return []
    cut = text.split("\n")
    return cut[:-1] if text.endswith("\n") else cut


def join_lines(lines) -> bytes:
    """Склеить БАЙТОВЫЕ строки - те, что пришли из данных."""
    return b"\n".join(lines)


def text_lines(lines) -> str:
    """Склеить ТЕКСТОВЫЕ строки - те, что команда сочинила сама.

    ⚠ Разделение существенное. Данные - байты и склеиваются байтами. А числа,
    имена файлов и заголовки команда порождает сама, из строки команды и
    подсчётов: они текст по природе, и кодируются один раз при отдаче.

    Смешаешь одно с другим - получишь падение на первом же непустом выводе,
    что и случилось при переводе на байты.
    """
    return "\n".join(lines)


def join_like(source: bytes, lines) -> bytes:
    """Собрать строки, СОХРАНИВ то, чем кончался исходный вход.

    ⚠ Команды, которые копируют строки - `head`, `tail`, `cat`, - не
    дописывают перевод, если его не было. Нормализуют его только те, кто
    строки перестраивает: `sort`, `uniq`, `cut`.
    """
    lines = list(lines)
    if not lines:
        return b""
    ending = b"\n" if source.endswith(b"\n") else b""
    return b"\n".join(lines) + ending


def to_text(data: bytes) -> str:
    """Расшифровать байты для посимвольной работы.

    ⚠ Зовётся ТОЛЬКО из веток, которым нужна посимвольная семантика: `-i`,
    `-f` и им подобные. Нерасшифровываемое заменяется, а не роняет работу:
    настоящие утилиты на двоичном не отказывают.
    """
    return data.decode(ENCODING, "replace")


def as_bytes(value) -> bytes:
    """Байты из чего угодно разумного - для удобства авторов команд."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if value is None:
        return b""
    return str(value).encode(ENCODING)


def looks_binary(data: bytes) -> bool:
    """Похоже ли на двоичное - по нулевому байту, как решают настоящие.

    ⚠ Нужно там, где настоящая утилита меняет поведение на двоичном: `grep`
    не печатает содержимое, а сообщает, что совпадение есть. Это не отказ.
    """
    return b"\0" in data[:8192]


class OutputCommand:
    """Explicit run-scoped I/O. Only the trusted handler sees the actual inputs."""

    @host("output", system=True)
    async def output(self, system, request):
        if system.output is None:
            return {"error": "Output is unavailable in this run."}
        return await system.output(system, request)

    async def transfer(self, ctx, kind, **fields):
        if not ctx.output_enabled:
            raise CommandFailure(1, "Output is unavailable in this run.\n")
        ctx.raise_if_cancelled()
        answer = await ctx.channel.call("output", {"kind": kind, **fields})
        if "error" in answer:
            raise CommandFailure(1, answer["error"] + "\n")
        return answer

    @staticmethod
    def position(value):
        if not value or len(value) > 10 or not value.isascii() or not value.isdecimal() or int(value) < 1:
            raise CommandFailure(1, "--input expects a position starting at 1.\n")
        return int(value)


# --- база для читающих файлы ----------------------------------------------


class ReadsFiles:
    """База команд, принимающих имена файлов (§2.2).

    ⚠ БАЗА НЕ ПОМЕЧЕНА @command, и это обязательно. Пометь её - и у каждого
    наследника окажется два размеченных главных метода, свой и унаследованный,
    а движок на это отказывает регистрацией.

    ⚠ И ловушка двух экземпляров действует здесь в полную силу: база живёт в
    обоих процессах, но это ДВА РАЗНЫХ объекта. Ничего из главного метода в
    хостовый через `self` не попадёт - только аргументами вызова.
    """

    #: Код при отсутствующем файле. ⚠ У настоящих он РАЗНЫЙ: `grep`, `sed` и
    #: `sort` дают 2, а `wc`, `head`, `cat`, `cut`, `uniq` - 1.
    missing_file_code = 1

    @host("read_named")
    async def read_named(self, access: Access, data: dict) -> Any:
        """Прочитать имена. Возвращает список пар «имя, содержимое».

        ⚠ Метод тонкий намеренно (§0.3): он только ходит наружу. Всё, что
        можно сделать без доступа - выбор строк, счёт, склейка, - делается в
        рабочем процессе.
        """
        results = []
        for path in data["paths"]:
            # ⚠ Отказ по КАЖДОМУ имени отдельно. Прежде первый же отказ ронял
            # весь вызов, и `cat а нет в` не выдавал ничего - а настоящий
            # печатает `а` и `в` и жалуется на `нет`.
            try:
                details = access.info(path)
                if details is None:
                    results.append({"path": path, "error": "missing"})
                    continue
                if details.get("directory"):
                    results.append({"path": path, "error": "directory"})
                    continue
                results.append({"path": path, "bytes": access.read(path)})
            except FileNotFoundError:
                results.append({"path": path, "error": "missing"})
            except PermissionError:
                results.append({"path": path, "error": "denied"})
        return results

    @host("walk_files")
    async def walk_files(self, access: Access, data: dict) -> Any:
        """Собрать имена файлов внутри указанных мест, вглубь.

        Возвращает найденные файлы и каталоги, в которые войти не дали.

        ⚠ На закрытом каталоге ВНУТРИ обхода - отметка и дальше, как у
        настоящего `grep -r`: `grep: ./out: Permission denied`, остальное
        ищется. Прежде обход падал целиком на первом же закрытом, и агент не
        получал ничего. Место, которое агент назвал сам, - обычный отказ.
        """
        found: list[str] = []
        закрытые: list[str] = []
        корни = list(data["roots"])
        pending = list(корни)
        while pending:
            current = pending.pop(0)
            details = access.info(current)
            if details is None:
                continue
            if not details.get("directory"):
                found.append(current)
                continue
            try:
                имена = access.listing(current)
            except PermissionError:
                if current in корни:
                    raise
                закрытые.append(current)
                continue
            for name in имена:
                # ⚠ Начало поиска сохраняется в пути, включая «.»: так печатает
                # настоящая, и её вывод подставляют в другие команды.
                pending.append(f"{current.rstrip('/')}/{name}")
        return {"files": sorted(found), "denied": закрытые}

    #: Сколько файлов не удалось прочесть. Экземпляр свой на каждый вызов.
    _ошибок = 0

    #: Команда читает ВЕСЬ вход до вывода и на первой беде обрывается.
    #:
    #: ⚠ Так устроен настоящий `sort`: он не может начать печатать, не прочтя
    #: всё, и на отсутствующем файле не выдаёт ничего, код 2. Прочие -
    #: `cat`, `wc`, `head`, `grep` - печатают доступное и жалуются на
    #: остальное.
    всё_или_ничего = False

    def итог(self, код: int) -> int:
        """Код возврата с учётом ошибок по файлам.

        ⚠ Как у настоящих: была беда хоть с одним файлом - в конце код беды
        (`missing_file_code`: 1 у cat, wc, head…, 2 у grep, sed, sort), даже
        если остальное отработало. Иначе `cat а нет в && echo ок` сказал бы
        «ок».
        """
        return self.missing_file_code if self._ошибок else код

    async def read_all(
        self, ctx, paths: list[str], silent: bool = False
    ) -> list[tuple[str, bytes]]:
        """Прочитать имена. Отказ по файлу - сообщение и ДАЛЬШЕ.

        ⚠ Прежде первый же отказ обрывал команду целиком: `cat а нет в` не
        выдавал ничего, хотя `а` и `в` доступны. Настоящие утилиты печатают
        доступное и жалуются на остальное. Код беды - в конце, через `итог`.

        Возвращаются только удачные. `silent` - не писать сообщений (`grep
        -s`), но ошибку всё равно учесть.

        ⚠ Тексты: отсутствующее - прежним сообщением (скрытое обязано быть
        неотличимо от несуществующего, буква в букву), запрещённое - как у
        утилиты, `cat: f: Permission denied`.
        """
        answer = await ctx.channel.call("read_named", {"paths": list(paths)})
        out: list[tuple[str, bytes]] = []
        for item in answer:
            беда = item.get("error")
            if беда is None:
                out.append((item["path"], item["bytes"]))
                continue
            self._ошибок += 1
            ctx.mark_incomplete()
            if silent:
                continue
            if беда == "missing":
                текст = render(CommandMessage.NO_SUCH_NAME, name=item["path"])
            elif беда == "directory":
                текст = render(CommandMessage.IS_A_DIRECTORY, name=item["path"])
            else:
                имя = declaration_of(type(self)).name
                текст = f"{имя}: {item['path']}: Permission denied"
            текст = текст if текст.endswith("\n") else текст + "\n"
            if self.всё_или_ничего:
                raise CommandFailure(self.missing_file_code, текст)
            ctx.write_error(текст)
        if self.всё_или_ничего and self._ошибок:
            # Сюда - только с `silent`: сообщение подавлено, обрыв тот же.
            raise CommandFailure(self.missing_file_code, "")
        return out

    async def input_bytes(
        self, ctx, paths: tuple[str, ...], silent: bool = False
    ) -> bytes:
        """Байты для работы: из файлов, если их назвали, иначе из конвейера.

        Такой порядок и в настоящих утилитах: имена файлов перекрывают вход.
        """
        if paths:
            chunks = await self.read_all(ctx, list(paths), silent)
            return b"".join(data for _, data in chunks)
        return ctx.data

    async def input_by_source(
        self, ctx, paths: tuple[str, ...], silent: bool = False
    ) -> list[tuple[str | None, bytes]]:
        """То же, но с сохранением того, откуда пришёл каждый кусок.

        Нужно `grep`, который при нескольких файлах помечает строки именем.
        None означает конвейер.
        """
        if paths:
            return await self.read_all(ctx, list(paths), silent)
        return [(None, ctx.data)]


class WritesFiles(ReadsFiles):
    """База команд, которые ещё и пишут: `sed -i` и роль записи."""

    @host("write_named")
    async def write_named(self, access: Access, data: dict) -> Any:
        access.write(data["path"], data["bytes"], append=bool(data.get("append")))
        return True
