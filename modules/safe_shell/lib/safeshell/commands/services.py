# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебные роли (ТЗ команд ЧАСТЬ 4а, §3.14 движкового ТЗ).

Три команды, которые движок зовёт САМ, встретив синтаксис:

    запись по имени        >  >>  2>  &>
    чтение по имени        <
    перечисление образцом  *  ?

⚠ Отдельного положения у них нет: тот же класс с двумя сторонами, тот же
обмен. Отличаются лишь тем, что зовутся по РОЛИ, а не по имени, - движок знает
три роли и не знает имён (§0.2 движкового ТЗ).

Не зарегистрированы - соответствующий синтаксис даёт отказ, а движок продолжает
работать. Это проверяется отдельно.
"""

from __future__ import annotations

from typing import Any

from ..declaration import Flag, command, host, main
from ..streams import ENCODING

from .base import Access, ReadsFiles, WritesFiles, refuse
from .messages import CommandMessage

#: Размер порции при чтении. Чтение целиком свело бы на нет весь смысл
#: запрос-ответа (§3.5 движкового ТЗ): гигабайтный файл приехал бы одним
#: обменом.
CHUNK = 256 * 1024


@command("__write", description="Store the input under a name.")
class WriteByName(WritesFiles):
    """Роль записи. Принимает байты и отдаёт их наружу под именем.

    ⚠ Прежде здесь стояло «принимает ЛЮБОЙ вид» и решалось, что делать с
    нетекстовым значением. Видов больше нет: приходят байты, они и пишутся.
    Картинка сохраняется файлом просто потому, что это те же байты.
    """

    @main
    async def run(self, ctx, name, append: bool = False, check_only: bool = False):
        # ⚠ `check_only` - спросить, можно ли писать, НЕ ЗАПИСЫВАЯ.
        #
        # Движок зовёт так ДО запуска звена, как bash открывает файл до
        # команды: не открылось - команда не запускается вовсе. Иначе
        # `rm x > запрещённое` удалил бы x и только потом отказал.
        #
        # Пробная запись пустого не годится: под `wo` она создала бы файл, и
        # настоящая запись следом получила бы «файл уже существует».
        if check_only:
            await ctx.channel.call(
                "check_write", {"path": name, "append": append}
            )
            return 0
        await ctx.channel.call(
            "write_named",
            {"path": name, "bytes": ctx.data, "append": append},
        )
        return 0

    @host("check_write")
    async def check_write(self, access: Access, data: dict) -> Any:
        """Проверить право, ничего не трогая.

        Доступ без правил проверки не умеет - тогда и проверять нечего.
        """
        проверить = getattr(access, "check_write", None)
        if проверить is not None:
            проверить(data["path"], append=bool(data.get("append")))
        return True


@command("__read", description="Read the contents stored under a name.")
class ReadByName(ReadsFiles):
    """Роль чтения. Отдаёт байты - других вариантов и не бывает.

    ⚠ Прежде роль объявляла вид БАЙТЫ, а движок при надобности превращал их в
    текст. Теперь превращать нечего и некому: команда получит байты и решит
    сама, нужна ли ей посимвольная работа.
    """

    @main
    async def run(self, ctx, name):
        collected = bytearray()
        offset = 0
        while True:
            part = await ctx.channel.call(
                "read_chunk", {"path": name, "offset": offset, "size": CHUNK}
            )
            # ⚠ Отказ - ошибкой ОС, а не текстом каталога: движок печатает
            # его как bash, `имя: No such file or directory`. Текст каталога
            # («There is no ... here») у `<` не похож ни на одну оболочку.
            if part.get("error") == "missing":
                raise FileNotFoundError(2, "No such file or directory")
            if part.get("error") == "directory":
                raise IsADirectoryError(21, "Is a directory")
            chunk = part.get("bytes") or b""
            if not chunk:
                break
            collected.extend(chunk)
            offset += len(chunk)
            if len(chunk) < CHUNK:
                break
        ctx.write(bytes(collected))
        return 0

    @host("read_chunk")
    async def read_chunk(self, access: Access, data: dict) -> Any:
        """Порция, а не файл целиком.

        ⚠ Без этого `cat` гигабайтного файла притащил бы гигабайт одним
        обменом, и весь смысл запрос-ответа пропал бы.
        """
        details = access.info(data["path"])
        if details is None:
            return {"error": "missing"}
        if details.get("directory"):
            return {"error": "directory"}
        # ⚠ Просим у доступа ИМЕННО ПОРЦИЮ. Прежде здесь читался весь файл
        # и резался на месте - на каждую из сорока четырёх порций.
        return {
            "bytes": access.read(data["path"], data["offset"], data["size"])
        }


@command("__list", description="List names matching a pattern.")
class ListByPattern:
    """Роль перечисления. Движок передаёт образец КАК ЕСТЬ и сам ничего не
    сравнивает: сравнение и учёт регистра - дело хранилища (§2.6).

    ⚠ Имена - ТЕКСТ, и это правильно: они приходят из строки команды и в неё
    же возвращаются. Наружу отдаются байтами, разделёнными переводом, потому
    что по конвейеру течёт поток байтов, а не список.

    Совпадений нет - возвращаем пусто, и движок оставит шаблон литералом, как
    в настоящей оболочке.
    """

    @main
    async def run(self, ctx, pattern):
        names = await ctx.channel.call("match_names", {"pattern": pattern})
        # Имена склеиваются переводом: по конвейеру течёт поток байтов.
        ctx.write(b"\n".join(имя.encode(ENCODING) for имя in names))
        return 0

    @host("match_names")
    async def match_names(self, access: Access, data: dict) -> Any:
        import fnmatch
        import posixpath

        pattern = data["pattern"]
        directory, _, tail = pattern.rpartition("/")
        place = directory or "."
        details = access.info(place)
        if details is None or not details.get("directory"):
            return []
        try:
            имена = access.listing(place)
        except PermissionError:
            # ⚠ Как в bash: шаблон в нечитаемый каталог просто не совпадает
            # и остаётся литералом - а не роняет всю строку.
            return []
        matched = [name for name in имена if fnmatch.fnmatchcase(name, tail)]
        if directory:
            return [posixpath.join(directory, name) for name in matched]
        return matched
