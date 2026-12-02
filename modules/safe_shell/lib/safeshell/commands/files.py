# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды файловой системы (ТЗ команд §4.1, §4.2, §4.4, ЧАСТЬ 5).

Все — обе стороны, и почти вся работа на хостовой: без доступа наружу здесь не
сделать ничего, а значит §0.3 не нарушается — переносить в рабочий процесс
нечего.

Исключение — `cat` и `find`: отбор по образцу и нумерация строк возможны без
доступа, и потому делаются в рабочем процессе.

⚠ Страховки (ЧАСТЬ 5) ставятся ТОЛЬКО там, где законное использование
практически не встречается. Иначе получим десяток новых расхождений с
настоящими утилитами вместо одного, а от расхождений мы уходим.
"""

from __future__ import annotations

from typing import Any

from ..declaration import Flag, command, host, main
from ..streams import ENCODING

from .base import (
    Access,
    ReadsFiles,
    join_like,
    join_lines,
    refuse,
    split_lines,
    text_lines,
    to_text,
    whole_number,
)
from .messages import CommandMessage

#: Имена, на которых команды изменения отказываются работать целиком.
#: ⚠ Список короткий намеренно: это страховка, а не политика.
WHOLE_PLACE = frozenset({"/", ".", "./", "*", "", "~"})


#: Множители размера уехали в finding.py вместе с командой.


def _human_size(size: int) -> str:
    """Размер как показывает `ls -h`: до трёх значащих, с буквой."""
    if size < 1024:
        return str(size)
    for letter, limit in (("K", 1024**2), ("M", 1024**3), ("G", 1024**4)):
        if size < limit:
            value = size / (limit / 1024)
            return f"{value:.0f}{letter}" if value >= 10 else f"{value:.1f}{letter}"
    return f"{size / 1024**4:.1f}T"


def _guard_target(command_name: str, target: str) -> None:
    """Страховка §5.2: отказ на корень, на рабочий каталог целиком и на пустую
    цель. Законного применения у этих трёх нет, поэтому расхождением с
    настоящими утилитами это не станет.
    """
    if target is None or target == "":
        raise refuse(CommandMessage.REFUSE_EMPTY_TARGET, command=command_name)
    if target.strip() in WHOLE_PLACE:
        raise refuse(CommandMessage.REFUSE_ROOT, command=command_name)


@command(
    "cat",
    result_codes=(0, 1),
    description="Write out the contents of files.",
    # §1.2: байты, а не текст. Файл может быть двоичным, а решать по
    # содержимому нельзя — вид объявляется заранее. Текстовые команды получат
    # его через единственную конверсию движка.
    flags=[
        Flag("-n", "--number", param="numbered",
             description="Number the output lines"),
        Flag("-b", "--number-nonblank", param="number_nonblank",
             description="Number only the non-empty lines"),
        Flag("-s", "--squeeze-blank", param="squeeze",
             description="Collapse runs of empty lines into one"),
        # ⚠ `-A` у нас это `-E` и `-T`. Настоящая добавляет ещё `-v` -
        # показ непечатаемых байтов; на кириллице он превращает текст в
        # `M-QM-^@`, то есть в нечитаемый мусор. См. NOT_COMPARED.
        Flag("-A", "--show-all", param="show_all",
             description="Show tabs as ^I and mark line ends with $"),
        Flag("-E", "--show-ends", param="show_ends",
             description="Mark line ends with $"),
        Flag("-T", "--show-tabs", param="show_tabs",
             description="Show tabs as ^I"),
    ],
    # ⚠ -n вынуждает считать содержимое текстом, значит с ним вид другой.
    # Ровно тот случай переопределения вида по флагу, ради которого механизм и
    # заведён.
)
class Cat(ReadsFiles):
    @main
    async def run(
        self,
        ctx,
        *paths,
        numbered: bool = False,
        number_nonblank: bool = False,
        squeeze: bool = False,
        show_all: bool = False,
        show_ends: bool = False,
        show_tabs: bool = False,
    ):
        shaping = (
            numbered or number_nonblank or squeeze
            or show_all or show_ends or show_tabs
        )
        data = await self.input_bytes(ctx, paths)

        # ⚠ Без флагов `cat` ПРОПУСКАЕТ БАЙТЫ НАСКВОЗЬ - ничего не разбирая.
        #
        # Отсюда `cat картинка | cat > копия` даёт копию побайтно: копировать
        # нечему мешать, если не смотреть внутрь. Прежде здесь объявлялся вид
        # БАЙТЫ, и следующее звено могло на нём отказать.
        if not shaping:
            ctx.write(data)
            return self.итог(0)

        # Флаги оформления работают со СТРОКАМИ БАЙТОВ: разделяет их байт
        # перевода, и разбирать содержимое для этого не нужно.
        lines = split_lines(data)

        if squeeze:
            kept: list[bytes] = []
            for line in lines:
                if line == b"" and kept and kept[-1] == b"":
                    continue
                kept.append(line)
            lines = kept

        out: list[bytes] = []
        number = 0
        for line in lines:
            shown = line
            if show_all or show_tabs:
                shown = shown.replace(b"\t", b"^I")
            if show_all or show_ends:
                shown += b"$"
            # ⚠ Номер - текст, строка - байты: склеиваем на байтовом уровне.
            # ⚠ `-b` нумерует только непустые и перебивает `-n`, как в настоящей.
            if number_nonblank:
                if line == b"":
                    # Пустая строка идёт без отступа, как в настоящей.
                    out.append(shown)
                    continue
                number += 1
                out.append(f"{number:>6}\t".encode(ENCODING) + shown)
            elif numbered:
                number += 1
                out.append(f"{number:>6}\t".encode(ENCODING) + shown)
            else:
                out.append(shown)
        ctx.write(join_like(data, out))
        return self.итог(0)


def directory_listing(name):
    return command(
        name,
        result_codes=(0, 1, 2),
        description=("List what is in a directory." if name == "ls" else
                     "List a directory using ls options, including -1 for names only."),
        differences=[
            "`-l` shows kind, size, time and name; permissions and owner are "
            "not shown",
        ],
        flags=[
            Flag("-a", "--all", param="all_names",
                 description="Include names starting with a dot"),
            Flag("-R", "--recursive", param="recursive",
                 description="Look inside directories too"),
            Flag("-l", param="long", description="Show kind and size as well"),
            Flag("-1", param="one_per_line", description="One name per line"),
            Flag("-r", "--reverse", param="reverse", description="Reverse the order"),
            Flag("-t", param="by_time", description="Sort by time, newest first"),
            Flag("-S", param="by_size", description="Sort by size, largest first"),
            Flag("-d", "--directory", param="itself",
                 description="Show the directory itself, not what is in it"),
            Flag("-h", "--human-readable", param="human",
                 description="Show sizes as K and M"),
        ],
    )


@directory_listing("ls")
class Ls(ReadsFiles):
    #: ⚠ У настоящего `ls` недоступное имя-аргумент - код 2 («серьёзная
    #: беда»), а не 1. Единица у него - мелочь вроде исчезнувшей по ходу записи.
    missing_file_code = 2

    @main
    async def run(
        self,
        ctx,
        *paths,
        all_names: bool = False,
        recursive: bool = False,
        long: bool = False,
        one_per_line: bool = False,
        reverse: bool = False,
        by_time: bool = False,
        by_size: bool = False,
        itself: bool = False,
        human: bool = False,
    ):
        answer = await ctx.channel.call(
            "list_place",
            {
                "paths": list(paths) or ["."],
                "recursive": recursive,
                "itself": itself,
            },
        )
        for item in answer:
            if item.get("error") == "missing":
                # ⚠ У `ls` недоступное ИМЯ-АРГУМЕНТ даёт код 2, а не 1:
                # единица у неё означает мелкую беду вроде исчезнувшей записи
                # во время обхода, двойка - что просили несуществующее.
                raise refuse(CommandMessage.NO_SUCH_NAME, code=2, name=item["path"])

        # Отбор и оформление — в рабочем процессе (§0.3): доступ наружу для них
        # не нужен.
        #
        # ⚠ Заголовок печатается только для КАТАЛОГОВ и только когда мест
        # больше одного - как в настоящей. `ls a.txt b.txt` выдаёт два имени,
        # а не два заголовка со своим именем под каждым; шаблон `ls *.txt`
        # раскрывается ровно в такой список, и заголовки там были бы мусором.
        # ⚠ С `-d` заголовков нет вовсе: показываем сам каталог, а не то,
        # что внутри, — значит и группировать нечего.
        places = [] if itself else [item for item in answer if item.get("is_place")]
        out: list[str] = []
        first = True
        закрытых = 0
        for item in answer:
            if item.get("denied"):
                # Как настоящий `ls -R`: сообщение и дальше, код 2 в конце.
                ctx.write_error(
                    f"ls: cannot open directory '{item['path']}': "
                    "Permission denied\n"
                )
                закрытых += 1
                continue
            entries = item["entries"]
            if itself:
                # ⚠ С `-d` имя не фильтруется как скрытое: его назвали прямо,
                # и `ls -d .` должен показать точку, а не пустоту.
                pass
            elif all_names:
                # ⚠ `-a` показывает и сам каталог, и родительский: настоящая
                # печатает `.` и `..`, и их часто и ищут.
                entries = [
                    {"name": ".", "directory": True, "size": 0, "modified": 0},
                    {"name": "..", "directory": True, "size": 0, "modified": 0},
                    *entries,
                ] if item.get("is_place") else entries
            else:
                entries = [e for e in entries if not e["name"].startswith(".")]
            # ⚠ Порядок: по времени, по размеру или по имени - и `-r` его
            # переворачивает, как в настоящей.
            if by_time:
                entries = sorted(
                    entries, key=lambda e: e.get("modified", 0), reverse=True
                )
            elif by_size:
                entries = sorted(
                    entries, key=lambda e: e.get("size", 0), reverse=True
                )
            else:
                entries = sorted(entries, key=lambda e: e["name"])
            if reverse:
                entries = list(reversed(entries))
            if item.get("is_place") and len(places) > 1:
                # ⚠ Формат как в настоящей: пустая строка между разделами,
                # заголовок с путём от начала обхода.
                if not first:
                    out.append("")
                out.append(f"{item['path']}:")
            first = False
            for entry in entries:
                if long:
                    # ⚠ Минимум полей, а не формат настоящей ls: полный формат
                    # обещал бы совместимость, которой нет.
                    kind = "dir " if entry["directory"] else "file"
                    # ⚠ Неизвестный размер - `?`, как у настоящего `ls`,
                    # когда сведений об имени получить нельзя.
                    if entry.get("size") is None:
                        size = "?"
                    elif human:
                        size = _human_size(entry["size"])
                    else:
                        size = str(entry["size"])
                    out.append(f"{kind} {size:>9} {entry['name']}")
                else:
                    out.append(entry["name"])
        # ⚠ Имена и размеры - ТЕКСТ: команда сочиняет их сама, из строки
        # команды и сведений о файлах. Кодируются один раз при отдаче.
        ctx.write(text_lines(out) + ("\n" if out else ""))
        return 2 if закрытых else 0

    @host("list_place")
    async def list_place(self, access: Access, data: dict) -> Any:
        results = []
        pending = list(data["paths"])
        if data.get("itself"):
            # `-d`: сам каталог, а не его содержимое.
            shown = []
            for place in pending:
                details = access.info(place)
                if details is None:
                    shown.append({"path": place, "error": "missing"})
                    continue
                shown.append({
                    "path": place,
                    "is_place": False,
                    "entries": [{
                        "name": place,
                        "directory": bool(details.get("directory")),
                        # ⚠ Нет сведений - None, а не выдуманный ноль. Для
                        # закрытых имён размер и время не отдаются.
                        "size": details.get("size"),
                        "modified": details.get("modified"),
                    }],
                })
            return shown
        seen: set[str] = set()
        while pending:
            place = pending.pop(0)
            if place in seen:
                continue
            seen.add(place)
            details = access.info(place)
            if details is None:
                results.append({"path": place, "error": "missing"})
                continue
            if not details.get("directory"):
                results.append(
                    {
                        "path": place,
                        "is_place": False,
                        "entries": [
                            {
                                "name": place,
                                "directory": False,
                                "size": details.get("size", 0),
                                "modified": details.get("modified", 0),
                            }
                        ],
                    }
                )
                continue
            entries = []
            try:
                имена = access.listing(place)
            except PermissionError:
                if place in data["paths"]:
                    # Место, которое агент назвал сам, - обычный отказ
                    # команды: `ls: закрыто: Permission denied`.
                    raise
                # ⚠ Как настоящий `ls -R`: на закрытом подкаталоге - сообщение
                # и дальше, а не падение всего листинга.
                results.append({"path": place, "denied": True})
                continue
            for name in имена:
                # ⚠ Путь склеивается С НАЧАЛОМ обхода, включая «.»: им же
                # печатается заголовок раздела в `ls -R`.
                child = f"{place.rstrip('/')}/{name}"
                about = access.info(child) or {}
                entries.append(
                    {
                        "name": name,
                        "directory": bool(about.get("directory")),
                        "size": about.get("size"),
                        "modified": about.get("modified"),
                    }
                )
                if data.get("recursive") and about.get("directory"):
                    pending.append(child)
            results.append({"path": place, "is_place": True, "entries": entries})
        return results


@directory_listing("dir")
class Dir(Ls):
    """List a directory using the same options as ls."""


@command("pwd", description="Print the current SafeShell directory.", result_codes=(0, 1))
class Pwd:
    @main
    async def run(self, ctx, *args):
        if args:
            ctx.write_error("pwd: expected no arguments\n")
            return 1
        if not ctx.location:
            ctx.write_error("pwd: no current directory\n")
            return 1
        ctx.write(ctx.location + "\n")
        return 0


@command(
    "mkdir",
    result_codes=(0, 1),
    description="Create a directory.",
    # §4.4: текст, и ничего не пишет. Не «любое»: с ним команда смогла бы стоять
    # в середине конвейера, ничего не передавая, и это выглядело бы работающим
    # конвейером, который молча теряет данные.
    flags=[
        Flag("-p", "--parents", param="parents",
             description="Create missing parent directories too"),
        Flag("-v", "--verbose", param="verbose",
             description="Say what was created"),
    ],
)
class Mkdir(ReadsFiles):
    @main
    async def run(self, ctx, *names, parents: bool = False, verbose: bool = False):
        said: list[str] = []
        if not names:
            raise refuse(CommandMessage.MISSING_ARGUMENT,
                         command="mkdir", what="a name for the new directory")
        for name in names:
            outcome = await ctx.channel.call(
                "make_place", {"path": name, "parents": parents}
            )
            if outcome.get("error") == "exists" and not parents:
                raise refuse(CommandMessage.NAME_EXISTS, name=name)
            if outcome.get("error") == "no_parent":
                raise refuse(CommandMessage.PARENT_MISSING, name=name)
            if verbose and not outcome.get("error"):
                said.append(f"mkdir: created directory '{name}'")
        # ⚠ Сообщения о сделанном - ТЕКСТ: команда сочиняет их из имён,
        # пришедших строкой команды. Кодируются один раз при отдаче.
        ctx.write(text_lines(said) + ("\n" if said else ""))
        return 0

    @host("make_place")
    async def make_place(self, access: Access, data: dict) -> Any:
        if access.info(data["path"]) is not None:
            return {"error": "exists"}
        try:
            access.make_directory(data["path"], parents=data["parents"])
        except FileNotFoundError:
            return {"error": "no_parent"}
        return {"ok": True}


@command(
    "mv",
    result_codes=(0, 1),
    description="Move or rename a file or directory.",
    flags=[
        Flag("-f", "--force", param="force",
             description="Replace the destination without asking"),
        Flag("-n", "--no-clobber", param="keep",
             description="Never replace an existing destination"),
        Flag("-v", "--verbose", param="verbose", description="Say what was moved"),
    ],
)
class Mv(ReadsFiles):
    @main
    async def run(
        self, ctx, *names, force: bool = False, keep: bool = False,
        verbose: bool = False,
    ):
        if len(names) != 2:
            raise refuse(CommandMessage.MISSING_ARGUMENT, command="mv",
                         what="a source name and a destination name")
        source, destination = names
        _guard_target("mv", source)
        _guard_target("mv", destination)
        # §5.2: бессмыслица в любом случае, законного применения нет.
        if source == destination:
            raise refuse(CommandMessage.REFUSE_SAME_PLACE)
        outcome = await ctx.channel.call(
            "move_name",
            {"source": source, "destination": destination, "keep": keep},
        )
        if outcome.get("error") == "missing":
            raise refuse(CommandMessage.NO_SUCH_NAME, name=source)
        if outcome.get("skipped"):
            # ⚠ Настоящая возвращает 1: она НЕ сделала того, о чём просили.
            # Ноль означал бы «перенесено», и следующий шаг цепочки через `&&`
            # выполнился бы зря.
            ctx.write("")
            return 1
        ctx.write(f"renamed '{source}' -> '{destination}'\n" if verbose else "")
        return 0

    @host("move_name")
    async def move_name(self, access: Access, data: dict) -> Any:
        if access.info(data["source"]) is None:
            return {"error": "missing"}
        if data.get("keep") and access.info(data["destination"]) is not None:
            return {"skipped": True}
        access.move(data["source"], data["destination"])
        return {"ok": True}


@command(
    "cp",
    result_codes=(0, 1),
    description="Copy a file or directory.",
    flags=[
        Flag("-r", "-R", "--recursive", param="recursive",
             description="Copy a directory and everything inside"),
        Flag("-f", "--force", param="force",
             description="Replace the destination without asking"),
        Flag("-n", "--no-clobber", param="keep",
             description="Never replace an existing destination"),
        Flag("-p", param="keep_details", description="Keep times and other details"),
        Flag("-a", "--archive", param="archive",
             description="Same as -r and -p together"),
        Flag("-v", "--verbose", param="verbose", description="Say what was copied"),
    ],
)
class Cp(ReadsFiles):
    @main
    async def run(
        self, ctx, *names, recursive: bool = False, force: bool = False,
        keep: bool = False, keep_details: bool = False, archive: bool = False,
        verbose: bool = False,
    ):
        recursive = recursive or archive
        if len(names) != 2:
            raise refuse(CommandMessage.MISSING_ARGUMENT, command="cp",
                         what="a source name and a destination name")
        source, destination = names
        _guard_target("cp", source)
        _guard_target("cp", destination)
        if source == destination:
            raise refuse(CommandMessage.REFUSE_SAME_PLACE)
        outcome = await ctx.channel.call(
            "copy_name",
            {
                "source": source, "destination": destination,
                "recursive": recursive, "keep": keep,
            },
        )
        if outcome.get("error") == "missing":
            raise refuse(CommandMessage.NO_SUCH_NAME, name=source)
        if outcome.get("error") == "directory":
            raise refuse(CommandMessage.NEEDS_RECURSIVE, name=source)
        if outcome.get("skipped"):
            ctx.write("")
            return 0
        ctx.write(f"'{source}' -> '{destination}'\n" if verbose else "")
        return 0

    @host("copy_name")
    async def copy_name(self, access: Access, data: dict) -> Any:
        details = access.info(data["source"])
        if details is None:
            return {"error": "missing"}
        if details.get("directory") and not data["recursive"]:
            return {"error": "directory"}
        if data.get("keep") and access.info(data["destination"]) is not None:
            return {"skipped": True}
        access.copy(data["source"], data["destination"], recursive=data["recursive"])
        return {"ok": True}


@command(
    "rm",
    result_codes=(0, 1),
    description="Remove files or directories.",
    flags=[
        Flag("-r", "-R", "--recursive", param="recursive",
             description="Remove a directory and everything inside"),
        Flag("-f", "--force", param="force",
             description="Do not complain about names that are not there"),
        Flag("-v", "--verbose", param="verbose", description="Say what was removed"),
    ],
)
class Rm(ReadsFiles):
    @main
    async def run(
        self, ctx, *names, recursive: bool = False, force: bool = False,
        verbose: bool = False,
    ):
        said: list[str] = []
        if not names:
            raise refuse(CommandMessage.REFUSE_EMPTY_TARGET, command="rm")
        # ⚠ Страховка §5.2. Прецедент: настоящая rm много лет отказывается
        # сносить корень, и это поведение по умолчанию.
        for name in names:
            _guard_target("rm", name)

        for name in names:
            outcome = await ctx.channel.call(
                "remove_name", {"path": name, "recursive": recursive}
            )
            if outcome.get("error") == "missing":
                if force:
                    continue
                raise refuse(CommandMessage.NO_SUCH_NAME, name=name)
            if outcome.get("error") == "directory":
                raise refuse(CommandMessage.NEEDS_RECURSIVE, name=name)
            if verbose and not outcome.get("error"):
                said.append(f"removed '{name}'")
        # ⚠ Сообщения о сделанном - ТЕКСТ: команда сочиняет их из имён,
        # пришедших строкой команды. Кодируются один раз при отдаче.
        ctx.write(text_lines(said) + ("\n" if said else ""))
        return 0

    @host("remove_name")
    async def remove_name(self, access: Access, data: dict) -> Any:
        details = access.info(data["path"])
        if details is None:
            return {"error": "missing"}
        if details.get("directory") and not data["recursive"]:
            return {"error": "directory"}
        access.remove(data["path"], recursive=data["recursive"])
        return {"ok": True}


@command(
    "cd",
    result_codes=(0, 1),
    description="Change the current directory.",
    differences=[
        "without an argument returns to the starting directory",
        "`cd -` is not allowed",
    ],
)
class Cd:
    """Сменить текущее место.

    ⚠ В bash это ВСТРОЕННАЯ команда оболочки, а не программа: внешний
    процесс не может сменить каталог родителю. У нас место живёт в состоянии
    прогона, и команда меняет его через `ctx.set_location` - без особых
    случаев в движке.

    ⚠ Проверяется КОНЕЧНЫЙ адрес - после свёртки `..`. Попасть можно только в
    место из перечня; скрытое неотличимо от несуществующего.

    `cd -` запрещён. Предыдущий каталог в состоянии прогона не хранится.
    """

    @main
    async def run(self, ctx, *args):
        if len(args) > 1:
            ctx.write_error("cd: too many arguments\n")
            return 1
        цель = args[0] if args else ""
        if цель == "-":
            ctx.write_error("cd: -: Operation not permitted\n")
            return 1
        место = await ctx.channel.call("enter", {"path": цель})
        # Место — адрес в пространстве путей оболочки. Тексты
        # отказов подписываются тем, что написал агент.
        ctx.set_location(место)
        ctx.write(b"")
        return 0

    @host("enter")
    async def enter(self, access: Access, data: dict) -> Any:
        войти = getattr(access, "enter", None)
        if войти is None:
            # Хост собран без стартового места и без правил: достраивать путь
            # не от чего, и смена места ни на что не повлияла бы.
            raise OSError(38, "Function not implemented")
        return войти(data["path"])
