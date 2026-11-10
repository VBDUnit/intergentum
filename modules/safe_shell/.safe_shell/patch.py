# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команда `patch` — маска GNU patch 2.7.6 поверх patchlib.

⚠ НЕ встроенная команда. Ядро SafeShell без зависимостей; эта команда зависит
от patchlib и потому лежит отдельным файлом команд. Хосту она передаётся путём,
как любой файл команд модуля.

⚠ patchlib берётся ИМПОРТОМ ПО ИМЕНИ (`import patchlib`) — той копией, что лежит
рядом с пакетом `safeshell` (в системе — `modules/safe_shell/lib/patchlib/`,
одна версия на все модули, сверяется инструментом копий). Своей копии у SafeShell
нет: две копии одной либы расходятся. Каталог над пакетом — первый в пути поиска
рабочего процесса, поэтому соседняя либа находится без настроек.

Разбор и применение правки — в рабочем процессе: либа чистая, доступа наружу ей
не нужно. Сторона хозяина только читает файлы и пишет результат.

⚠ Эталон — живые прогоны GNU patch 2.7.6 БЕЗ терминала: так её видит агент в
любой обвязке. Без терминала GNU patch не ждёт ответа на свои вопросы, а печатает
их и берёт ответ по умолчанию («Assume -R? [n]», «Apply anyway? [n]», «Skip this
patch? [y]»). Мы печатаем то же самое — это часть вывода, который модель знает.

⚠ Поведение по умолчанию — как у настоящей, а не как удобнее:
- без `-p` имя файла — последнее звено пути (`a/src/x.py` → `x.py`);
- правка ложится частично: удачные ханки записаны, неудачные — в `ИМЯ.rej`;
- при несовпадении (смещение, fuzz, отказ) рядом кладётся `ИМЯ.orig`.

⚠ Имена с `..` и абсолютные — «can't find file to patch», как у настоящей:
она такие имена не трогает. У нас они не уходят даже к стороне хозяина.

Отличия от настоящей — в `differences` ниже; там же правило: ЧТО, а не ПОЧЕМУ.
"""

from __future__ import annotations

from typing import Any

from safeshell.declaration import Flag, command, host, main

#: Разделитель в блоке «The text leading up to this was» — как у настоящей.
_ЧЕРТА = "-" * 26

#: Исходы ханка, которые у настоящей — «FAILED».
_ЛЕГЛО = "applied"
_УЖЕ = "already-applied"


def _число(значение: str | None, что: str) -> tuple[int | None, str | None]:
    """Значение `-p` / `-F`: целое или текст отказа как у настоящей."""
    if значение is None:
        return None, None
    if not значение.isdigit():
        return None, f"patch: **** {что} {значение} is not a number\n"
    return int(значение), None


def _опасное(имя: str) -> bool:
    """Имя, которое настоящая не тронет: абсолютное или с `..`.

    Абсолютное - в любом стиле: `/…`, `C:…`, `\\…`. Правила доступа такое имя
    всё равно проверили бы, но настоящая `patch` его не трогает вовсе, и к
    стороне хозяина оно не уходит.
    """
    if имя.startswith(("/", "\\")) or (len(имя) >= 2 and имя[1] == ":" and имя[0].isalpha()):
        return True
    return ".." in имя.replace("\\", "/").split("/")


def _ханков(n: int) -> str:
    return f"{n} out of {n} hunk{'s' if n != 1 else ''}"


def _из(n: int, всего: int) -> str:
    return f"{n} out of {всего} hunk{'s' if всего != 1 else ''}"


def _заголовок_ханка(h) -> str:
    """`@@ -a,b +c,d @@` для файла отказов — из чисел ханка или его строк."""
    старых = sum(1 for tag, _ in h.ops if tag in (" ", "-"))
    новых = sum(1 for tag, _ in h.ops if tag in (" ", "+"))
    a = h.old_start if h.old_start is not None else (h.hint_line or 1)
    c = h.new_start if h.new_start is not None else a
    return f"@@ -{a},{старых} +{c},{новых} @@"


def _отказы(op, номера: set[int]) -> str:
    """Текст `.rej`: заголовки файла и не легшие ханки — как у настоящей."""
    старое = op.path
    новое = op.new_path or op.path
    строки = [f"--- {старое}", f"+++ {новое}"]
    for h in op.hunks:
        if h.index not in номера:
            continue
        строки.append(_заголовок_ханка(h))
        строки.extend(tag + text for tag, text in h.ops)
    return "\n".join(строки) + "\n"


@command(
    "patch",
    result_codes=(0, 1, 2),
    description="Apply a diff file to an original.",
    differences=[
        "a hunk also matches across spaces, indentation, quotes, dashes, "
        "line endings and typos",
        "wrong line counts in a hunk header are recounted",
        "`-t` skips a previously applied patch instead of reversing it",
        "only unified and git diffs are read; `-c`, `-e`, `-n` and "
        "`--merge` are not allowed",
        "file modes from git headers are not changed",
        "fuzz never leaves fewer than two lines of a hunk to find its place",
    ],
    flags=[
        Flag("-p", "--strip", param="strip", takes_value=True,
             description="Remove N leading directories from file names"),
        Flag("-i", "--input", param="patch_file", takes_value=True,
             description="Read the patch from this file"),
        Flag("-o", "--output", param="output", takes_value=True,
             description="Write the result to this file; - for stdout"),
        Flag("-d", "--directory", param="directory", takes_value=True,
             description="Work in this directory"),
        Flag("-r", "--reject-file", param="reject_file", takes_value=True,
             description="Put rejected hunks in this file; - for none"),
        Flag("-F", "--fuzz", param="fuzz", takes_value=True,
             description="Lines of context that may be ignored (default 2)"),
        Flag("-R", "--reverse", param="reverse",
             description="Undo the patch"),
        Flag("-N", "--forward", param="forward",
             description="Skip patches that seem already applied"),
        Flag("-t", "--batch", param="batch",
             description="Ask no questions"),
        Flag("-f", "--force", param="force",
             description="Ask no questions and apply anyway"),
        Flag("-s", "--silent", "--quiet", param="silent",
             description="Print only errors"),
        Flag("-E", "--remove-empty-files", param="remove_empty",
             description="Remove files that become empty"),
        Flag("-b", "--backup", param="backup",
             description="Keep the original as NAME.orig"),
        Flag("--backup-if-mismatch", param="backup_mismatch",
             description="Keep NAME.orig when the patch does not match exactly"),
        Flag("--no-backup-if-mismatch", param="no_backup",
             description="Do not keep NAME.orig on mismatch"),
        Flag("--dry-run", param="dry_run",
             description="Show what would happen, change nothing"),
        Flag("-u", "--unified", param="unified",
             description="Read the patch as a unified diff"),
        Flag("-l", "--ignore-whitespace", param="ignore_whitespace",
             description="Ignore changes in spaces when matching"),
    ],
)
class Patch:
    #: Беда с файлом, не пойманная командой, — у настоящей это «****», код 2.
    missing_file_code = 2

    @main
    async def run(
        self, ctx, *args,
        strip=None, patch_file=None, output=None, directory=None,
        reject_file=None, fuzz=None, reverse=False, forward=False,
        batch=False, force=False, silent=False, remove_empty=False,
        backup=False, backup_mismatch=False, no_backup=False, dry_run=False,
        unified=False, ignore_whitespace=False,
    ):
        # ⚠ Либа — в рабочем процессе и только здесь: файл команд грузит и
        # хозяин, а ему разбор правок не нужен, и patchlib в его пути может не быть.
        import patchlib

        if len(args) > 2:
            ctx.write_error(
                f"patch: {args[2]}: extra operand\n"
                "patch: Try 'patch --help' for more information.\n"
            )
            return 2
        срез, беда = _число(strip, "strip count")
        if беда is None:
            нечёткость, беда = _число(fuzz, "fuzz factor")
        if беда is not None:
            ctx.write_error(беда)
            return 2

        def место(имя: str) -> str:
            # `-d` — «перейти туда до всего остального»: к нему относятся все
            # имена, и из правки, и из строки команды.
            if not directory or имя.startswith("/"):
                return имя
            return f"{directory.rstrip('/')}/{имя}"

        # --- текст правки -------------------------------------------------
        откуда = patch_file if patch_file is not None else (
            args[1] if len(args) > 1 else None)
        if откуда is not None and откуда != "-":
            ответ = await ctx.channel.call("read_patch", {"path": место(откуда)})
            if ответ.get("missing"):
                ctx.write_error(
                    f"patch: **** Can't open patch file {откуда} : "
                    "No such file or directory\n"
                )
                return 2
            сырьё = ответ["data"]
        else:
            сырьё = ctx.data
        if not сырьё:
            # Как у настоящей: пустой вход — ничего не делать, код 0.
            ctx.write(b"")
            return 0
        try:
            текст = сырьё.decode("utf-8")
        except UnicodeDecodeError:
            текст = сырьё.decode("cp1251")
        строки_правки = текст.replace("\r\n", "\n").split("\n")

        правка = patchlib.parse(текст, format="unified", strip=срез)
        if правка.errors:
            ctx.write_error(self._беда_разбора(правка, строки_правки))
            return 2
        исходная = правка
        if reverse:
            правка = patchlib.reverse(правка)

        # --- имена ---------------------------------------------------------
        for op in правка.files:
            if args:
                # Имя файла в строке команды — правка ложится на него.
                op.path = args[0]
                op.new_path = None if op.kind not in ("rename", "copy") else op.new_path
            elif срез is None:
                # ⚠ Без `-p` настоящая берёт последнее звено пути.
                op.path = op.path.rsplit("/", 1)[-1] if op.path != "/dev/null" else op.path
                if op.new_path:
                    op.new_path = op.new_path.rsplit("/", 1)[-1]
        опасные = {
            k for k, op in enumerate(правка.files)
            if not args and (_опасное(op.path) or (op.new_path and _опасное(op.new_path)))
        }
        рабочие = [op for k, op in enumerate(правка.files) if k not in опасные]
        часть = patchlib.Patch(format=правка.format, files=рабочие)

        прочитано = await ctx.channel.call(
            "read_targets", {"paths": [место(p) for p in часть.paths()]}
        )
        файлы = dict(zip(часть.paths(), прочитано))

        настройки = {"atomic": False}
        if нечёткость is not None:
            настройки["max_fuzz"] = нечёткость
        опции = patchlib.make_options("compat", **настройки)
        итог = (patchlib.check if dry_run else patchlib.apply)(часть, файлы, опции)
        if итог.status in ("malformed", "truncated", "too-large", "too-expensive"):
            первая = итог.message.removeprefix("patch: ").split("\n", 1)[0]
            ctx.write_error(f"patch: **** {первая}\n")
            return 2

        # --- отчёт и запись ------------------------------------------------
        вывод: list[str] = []
        код = 0
        запись: list[tuple[str, bytes | None]] = []
        копии: list[tuple[str, bytes]] = []
        отказы_общие: list[str] = []
        в_вывод = b""
        глагол = "checking" if dry_run else "patching"
        планы = iter(итог.files)

        def скажи(строка: str, всегда: bool = False) -> None:
            if всегда or not silent:
                вывод.append(строка)

        def хвост_отказов(имя: str) -> str:
            if dry_run or reject_file == "-":
                return ""
            return f" -- saving rejects to file {reject_file or имя + '.rej'}"

        def сохрани_отказы(имя: str, текст_отказов: str) -> None:
            if dry_run or reject_file == "-":
                return
            if reject_file:
                отказы_общие.append(текст_отказов)
            else:
                запись.append((место(имя + ".rej"), текст_отказов.encode("utf-8")))

        for k, op in enumerate(правка.files):
            исходный_op = исходная.files[k]
            if k in опасные:
                код = 1
                self._не_найден(скажи, исходный_op, строки_правки, срез, silent)
                continue
            план = next(планы)
            имя = op.new_path or op.path
            ханки = план.hunks
            всего = len(ханки)

            if план.error == "file-missing":
                код = 1
                self._не_найден(скажи, исходный_op, строки_правки, срез, silent)
                continue
            if план.error == "file-exists":
                код = 1
                скажи(f"The next patch would create the file {имя},", всегда=True)
                if forward or batch:
                    скажи("which already exists!  Skipping patch.", всегда=True)
                else:
                    скажи("which already exists!  Assume -R? [n] ", всегда=True)
                    скажи("Apply anyway? [n] ", всегда=True)
                    скажи("Skipping patch.")
                скажи(f"{_ханков(len(op.hunks))} ignored", всегда=True)
                continue
            if план.error == "binary":
                код = 1
                скажи(f"File {имя}: git binary diffs are not supported.", всегда=True)
                continue

            показать = имя
            if output is not None:
                скажи(f"{глагол} file {output} (read from {op.path})")
                показать = output
            elif op.kind == "rename":
                скажи(f"{глагол} file {имя} (renamed from {op.path})")
            elif op.kind == "copy":
                скажи(f"{глагол} file {имя} (copied from {op.path})")
            else:
                скажи(f"{глагол} file {имя}")
            if план.error:
                код = 1
                скажи(план.message, всегда=True)
                continue

            уже = [h for h in ханки if h.status == _УЖЕ]
            if ханки and len(уже) == всего and not force:
                # Весь файл уже в нужном виде — «Reversed (or previously
                # applied)». Без терминала настоящая печатает вопросы и берёт
                # ответ по умолчанию. `-t` у нас — как `-N` (см. differences).
                код = 1
                if forward or batch:
                    скажи("Reversed (or previously applied) patch detected!  "
                          "Skipping patch.", всегда=True)
                else:
                    скажи("Reversed (or previously applied) patch detected!  "
                          "Assume -R? [n] ", всегда=True)
                    скажи("Apply anyway? [n] ", всегда=True)
                    скажи("Skipping patch.")
                скажи(f"{_ханков(всего)} ignored{хвост_отказов(показать)}",
                      всегда=True)
                сохрани_отказы(показать, _отказы(op, {h.index for h in уже}))
                continue

            упавшие: set[int] = set()
            несовпадение = False
            for h in ханки:
                if h.status == _ЛЕГЛО:
                    части = []
                    if h.fuzz:
                        части.append(f" with fuzz {h.fuzz}")
                    if h.offset:
                        части.append(
                            f" (offset {h.offset} line{'s' if abs(h.offset) != 1 else ''})")
                    if части:
                        скажи(f"Hunk #{h.index} succeeded at "
                              f"{h.new_line or h.found_line}{''.join(части)}.")
                    if h.fuzz or h.offset or (h.level and h.level != "exact"):
                        несовпадение = True
                else:
                    # ⚠ «Уже применён» посреди файла и всё прочее — у настоящей
                    # это FAILED: ханк не лёг.
                    упавшие.add(h.index)
                    несовпадение = True
                    скажи(f"Hunk #{h.index} FAILED at {h.hint_line or h.found_line or 1}.")
            if упавшие:
                код = 1
                скажи(f"{_из(len(упавшие), всего)} FAILED{хвост_отказов(показать)}",
                      всегда=True)
                сохрани_отказы(показать, _отказы(op, упавшие))
            if dry_run:
                continue

            новое = итог.outputs.get(имя, итог.outputs.get(op.path, ...))
            было = файлы.get(op.path)
            if output is not None:
                часть_вывода = новое if isinstance(новое, bytes) else (было or b"")
                в_вывод += часть_вывода
                continue
            if op.kind == "update" and было is not None and (
                backup or (несовпадение and not no_backup)
            ):
                копии.append((место(op.path + ".orig"), было))
            if новое is ...:
                continue
            for путь, данные in итог.outputs.items():
                if путь not in (op.path, op.new_path):
                    continue
                if данные is not None and remove_empty and данные == b"":
                    данные = None
                запись.append((место(путь), данные))

        if отказы_общие and reject_file not in ("/dev/null",):
            запись.append((место(reject_file), "".join(отказы_общие).encode("utf-8")))
        if output is not None and not dry_run and output != "-":
            запись.insert(0, (место(output), в_вывод))

        if not dry_run and (запись or копии):
            await ctx.channel.call(
                "write_results",
                {"backups": [list(x) for x in копии],
                 "writes": [list(x) for x in запись]},
            )

        текст_вывода = ("\n".join(вывод) + "\n") if вывод else ""
        if output == "-" and not dry_run:
            # `-o -`: результат в stdout, сообщения — в stderr, как у настоящей.
            ctx.write_error(текст_вывода)
            ctx.write(в_вывод)
        else:
            ctx.write(текст_вывода)
        return код

    # ------------------------------------------------------------------
    @staticmethod
    def _беда_разбора(правка, строки: list[str]) -> str:
        """Текст фатального отказа разбора — как у настоящей."""
        заметка = правка.errors[0]
        if заметка.code == "truncated":
            return "patch: **** unexpected end of file in patch\n"
        if заметка.code == "too-large":
            return f"patch: **** {заметка.text}\n"
        if not правка.files:
            return "patch: **** Only garbage was found in the patch input.\n"
        if заметка.line and 0 < заметка.line <= len(строки):
            return (f"patch: **** malformed patch at line {заметка.line}: "
                    f"{строки[заметка.line - 1]}\n")
        return f"patch: **** {заметка.text}\n"

    @staticmethod
    def _не_найден(скажи, op, строки: list[str], срез, silent: bool) -> None:
        """Блок «can't find file to patch» — как у настоящей без терминала."""
        начало = op.source_line or 1
        строка = op.hunks[0].source_line if op.hunks and op.hunks[0].source_line else начало
        скажи(f"can't find file to patch at input line {строка}")
        if срез is None:
            скажи("Perhaps you should have used the -p or --strip option?")
        else:
            скажи("Perhaps you used the wrong -p or --strip option?")
        скажи("The text leading up to this was:", всегда=True)
        скажи(_ЧЕРТА, всегда=True)
        for текст in строки[начало - 1:строка - 1]:
            скажи("|" + текст, всегда=True)
        скажи(_ЧЕРТА, всегда=True)
        скажи("File to patch: ", всегда=True)
        скажи("Skip this patch? [y] ", всегда=True)
        скажи("Skipping patch.")
        скажи(f"{_ханков(len(op.hunks))} ignored", всегда=True)

    # --- сторона хозяина ---------------------------------------------------
    @host("read_patch")
    async def read_patch(self, access, data: dict) -> Any:
        сведения = access.info(data["path"])
        if сведения is None or сведения.get("directory"):
            return {"missing": True}
        return {"data": access.read(data["path"])}

    @host("read_targets")
    async def read_targets(self, access, data: dict) -> Any:
        # ⚠ Пути — как их написал агент (с `-d` спереди): обёртка правил
        # достроит их от текущего места и подпишет отказ тем же именем.
        прочитано: list[bytes | None] = []
        for путь in data["paths"]:
            сведения = access.info(путь)
            if сведения is None or сведения.get("directory"):
                прочитано.append(None)
            else:
                прочитано.append(access.read(путь))
        return прочитано

    @host("write_results")
    async def write_results(self, access, data: dict) -> Any:
        # ⚠ Сначала проверка ВСЕХ записей, потом запись: отказ на третьем файле
        # не должен оставить два первых изменёнными.
        проверка = getattr(access, "check_write", None)
        if проверка is not None:
            for путь, данные in [*data["backups"], *data["writes"]]:
                if данные is not None:
                    проверка(путь)
        for путь, данные in data["backups"]:
            access.write(путь, данные)
        for путь, данные in data["writes"]:
            if данные is None:
                if access.info(путь) is not None:
                    access.remove(путь)
            else:
                access.write(путь, данные)
        return {"ok": True}
