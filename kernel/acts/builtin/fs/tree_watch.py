# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейства `fs.tree.*` и `fs.watch.*` — обход дерева пачками и публичное наблюдение за изменениями (ТЗ
`TZ_kernel_fs_watcher` §1.1–§1.2; решения владельца 24.10).

`fs.tree.*` — сессия обхода: `begin` кладёт в карантин генератор обхода в глубину, `next` отдаёт до `TREE_BATCH`
записей `TreeEntry`, пустой кортеж — обход кончился. Корень — папка (файл — `NotADirectoryError`); ссылки на папки не
разыменовываются (цикла не бывает); папка без прав на чтение видна записью, внутрь обход не заходит. Каждая папка
читается целиком и сразу закрывается: между вызовами `next` открытых дескрипторов нет.

`fs.watch.*` — одно наблюдение на путь (решение 4): `begin` создаёт нативный наблюдатель ОС (`watchers.create_tree`);
механизма нет или он не поднялся — `OSError(ENOTSUP)`, своего опроса внутри публичного акта нет: запасной режим живёт
в наблюдателе ядра (решение 3). `next` — накопленные `WatchEvent` без ожидания.
"""
import errno
import os
import stat

from kernel.acts.builtin._shared import check_path, diag, local_time as _local
from kernel.acts.builtin.watch import watchers
from kernel.acts.errors import ActRefusedTypeError
from kernel.acts.results import TreeEntry

#: Записей за один `fs.tree.next`: 512 — пачка, которой дерево в десятки тысяч файлов читается за десятки вызовов.
TREE_BATCH = 512


def _walk(root, recursive, mtime):
    """Генератор `TreeEntry` в глубину; путь — относительно корня, разделитель ОС."""
    pending = ['']
    while pending:
        relative = pending.pop()
        directory = os.path.join(root, relative) if relative else root
        try:
            with os.scandir(directory) as found:
                entries = sorted(found, key=lambda entry: entry.name)
        except PermissionError:
            continue                          # папка уже отдана записью; внутрь без прав не заходим (докстрока)
        except FileNotFoundError:
            continue                          # папку удалили между записью и обходом — её содержимого больше нет
        subdirs = []
        for entry in entries:
            path = os.path.join(relative, entry.name) if relative else entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                info = entry.stat(follow_symlinks=False)
            except OSError:
                yield TreeEntry(path, False, False, None, None, None)     # исчез или недоступен — узнать нечего
                continue
            is_file = stat.S_ISREG(info.st_mode) or (stat.S_ISLNK(info.st_mode) and not is_dir)
            size = 0 if is_dir else info.st_size
            yield TreeEntry(path, is_dir, is_file, size, _local(info.st_mtime) if mtime else None,
                            info.st_mtime_ns if mtime else None)
            if is_dir and recursive:
                subdirs.append(path)
        pending.extend(reversed(subdirs))


def tree_begin(path, recursive=True, mtime=False, *, quarantine):
    root = check_path(path)
    try:
        info = os.stat(root)
    except OSError as error:
        raise diag(error, path) from None
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(f'обход дерева — от папки, а это файл: {path}')
    return quarantine.issue_talon(_walk(root, bool(recursive), bool(mtime)))


def tree_next(talon, *, quarantine):
    walker = quarantine.by_talon(talon)
    batch = []
    for entry in walker:
        batch.append(entry)
        if len(batch) == TREE_BATCH:
            break
    return tuple(batch)


def tree_finish(talon, *, quarantine):
    quarantine.revoke_talon(talon).close()
    return None


def watch_begin(path, recursive=False, *, quarantine):
    if not isinstance(recursive, bool):
        raise ActRefusedTypeError(f'fs.watch.begin: recursive — bool, получено {type(recursive).__name__}')
    root = check_path(path)
    try:
        watcher = watchers.create_tree(root, recursive)
    except watchers.WatchUnsupportedError as error:
        raise OSError(errno.ENOTSUP, f'нативного наблюдения нет: {error}', path) from None
    except OSError as error:
        raise diag(error, path) from None
    return quarantine.issue_talon(watcher)


def watch_next(talon, *, quarantine):
    return quarantine.by_talon(talon).drain()


def watch_finish(talon, *, quarantine):
    quarantine.revoke_talon(talon).close()
    return None
