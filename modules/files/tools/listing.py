# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы листинга (арх §7, группа `file_listing`): `list_dir` (ТЗ «Порядок 04.11» §1 — вместо `list_files`,
`list_directories`, `directory_tree`), `get_file_info`, `get_directory_info`. Листающие попадают в путь нечётко (вид `READ`), проверяющие существование —
нет (вид `EXISTING`: «не найден; похожие»). Все — РЕСТАРТ после загрузки снимка (чтение факта). У всех — `format`:
`yaml` — ответ данными (решение архитектора 27.10), ключи — `path`, `note` (если путь угадан), дальше по тулу."""
import stat

from modules.files import globbing, state, texts
from modules.files.tools import paths
from modules.files.tools.common import (FORMAT_YAML, GROUP_LISTING, RESTART, argument, as_bool, as_format, as_int,
                                        context_argument, data_answer, format_argument, joined, refuse, tool)
from modules.files.tools.textfile import entries as folder_entries
from modules.files.tools.textfile import info as file_info
from modules.files.tools.textfile import moment
from modules.files.tools.textfile import stamp

COMPRESS = 'Из содержимого {{path}} оставь только то, что нужно для: {{context}}'


def _case_sensitive():
    return state.PLATFORM not in ('win32', 'darwin')


async def _folder(path_text):
    located = await paths.locate_async(path_text, paths.READ, 'path')
    found = await file_info(located.path)
    if found is not None and not found.is_dir:
        raise refuse('not_a_dir', path=located.path)
    return located


async def _rows(folder, entries):
    """Записи папки для ответа данными (письмо сессии gui 30.10): имя целиком, вид как в кадре дерева (`d` / `f` /
    `l`), размер, даты, флаги, путь, который примут тулы, и номер записи дерева файлов (`None` — записи в дереве нет:
    вне рабочей папки и публичных дисков или папка не взята в модель потолком). Даты и права — сведениями о каждой
    записи; запись исчезла между перечнем и сведениями — без них."""
    from modules.files import tree_model, tree_scan
    rows = []
    for entry in entries:
        child = folder.rstrip('/') + '/' + entry.name
        try:
            found = await file_info(child)
        except OSError:
            found = None
        flags = tree_scan.entry_flags(entry.name, found.mode if found is not None else None)
        rows.append({'name': entry.name, 'kind': tree_scan.entry_kind(entry) or tree_model.LINK,
                     'size': found.size if found is not None else entry.size,
                     'modified': moment(found.modified if found is not None else entry.modified),
                     'created': moment(found.created if found is not None else None),
                     'hidden': bool(flags & tree_model.FLAG_HIDDEN), 'readonly': bool(flags & tree_model.FLAG_READONLY),
                     'id': tree_scan.entry_id_of(child), 'path': child})
    return rows


def _mode(value):
    return stat.filemode(value) if isinstance(value, int) else '?'


async def get_file_info(path, format=None, context=None):
    form = as_format(format)
    located = await paths.locate_async(path, paths.EXISTING, 'path')
    found = await file_info(located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    if form == FORMAT_YAML:
        return data_answer(located, size=found.size, modified=moment(found.modified), created=moment(found.created),
                     mode=_mode(found.mode), stamp=stamp(found, located.path))
    return texts.text('file_info', path=located.path, size=found.size, modified=moment(found.modified),
                      created=moment(found.created), mode=_mode(found.mode), stamp=stamp(found, located.path))


async def get_directory_info(path, format=None, context=None):
    form = as_format(format)
    located = await paths.locate_async(path, paths.EXISTING, 'path')
    found = await file_info(located.path)
    if not found.is_dir:
        raise refuse('not_a_dir', path=located.path)
    count = len(await folder_entries(located.path))
    if form == FORMAT_YAML:
        return data_answer(located, count=count, modified=moment(found.modified), created=moment(found.created),
                     mode=_mode(found.mode))
    return texts.text('dir_info', path=located.path, count=count, modified=moment(found.modified),
                      created=moment(found.created), mode=_mode(found.mode))


async def _sorted_entries(folder):
    try:
        listed = await folder_entries(folder)
    except (PermissionError, FileNotFoundError, NotADirectoryError):
        return ()
    return sorted(listed, key=lambda entry: (not entry.is_dir, entry.name.casefold()))


def _shown(entries, *, files, folders, patterns):
    """Что из записей папки показать: папки — все, если просили папки (маска по ним не бьёт: иначе по дереву не
    пройти); файлы — по маске, если просили файлы. Порядок `_sorted_entries` — папки первыми — сохраняется."""
    return [entry for entry in entries
            if (folders if entry.is_dir else files and globbing.any_matches(entry.name, patterns, _case_sensitive()))]


async def list_dir(path, files=None, folders=None, max_depth=None, filter=None, max_entries=None, format=None,
                   context=None):
    """Содержимое папки (ТЗ «Порядок 04.11» §1): один тул вместо прежних трёх. Обход в глубину стеком итераторов,
    каждая папка — сразу под своей строкой, отступ — по уровню; файлы — с размером. По умолчанию один уровень
    (`[tools].list_depth`); потолки глубины и числа записей оглашаются в конце. `format=yaml` — записи `_rows`
    вложенными списками `entries` (папка на потолке глубины — без `entries`), потолки — `cut_at` / `depth_limit`."""
    form = as_format(format)
    settings = state.SETTINGS.tools
    want_files = as_bool('files', files) if files is not None else True
    want_folders = as_bool('folders', folders) if folders is not None else True
    depth_limit = as_int('max_depth', max_depth if max_depth is not None else settings.list_depth, low=1, high=64)
    entry_limit = as_int('max_entries', max_entries if max_entries is not None else settings.tree_max_entries, low=1)
    if not want_files and not want_folders:
        raise refuse('list_nothing_asked')
    patterns = globbing.split_patterns(filter or settings.list_filter) or ('*',)
    located = await _folder(path)
    lines = []
    root = []
    count = 0
    cut = deep = False
    stack = [(iter(_shown(await _sorted_entries(located.path), files=want_files, folders=want_folders,
                          patterns=patterns)), located.path.rstrip('/'), 1, root)]
    while stack:
        iterator, folder, depth, children = stack[-1]
        entry = next(iterator, None)
        if entry is None:
            stack.pop()
            continue
        if count >= entry_limit:
            cut = True
            break
        count += 1
        size = '' if entry.is_dir or entry.size is None else f'  ({entry.size} B)'
        lines.append('  ' * (depth - 1) + entry.name + ('/' if entry.is_dir else '') + size)
        if form == FORMAT_YAML:
            node = (await _rows(folder, (entry,)))[0]
            children.append(node)
        if entry.is_dir:
            if depth < depth_limit:
                child = folder + '/' + entry.name
                nested = []
                if form == FORMAT_YAML:
                    node['entries'] = nested
                listed = await _sorted_entries(child)
                stack.append((iter(_shown(listed, files=want_files, folders=want_folders, patterns=patterns)), child,
                              depth + 1, nested))
            else:
                deep = True
    if form == FORMAT_YAML:
        limits = {'cut_at': entry_limit} if cut else {'depth_limit': depth_limit} if deep else {}
        return data_answer(located, entries=root, **limits)
    if not lines:
        return joined(located.note, texts.text('listing_empty', path=located.path))
    lines.insert(0, texts.text('listing_header', path=located.path, count=count))
    if cut:
        lines.append(texts.text('tree_cut', limit=entry_limit))
    elif deep:
        lines.append(texts.text('tree_deep', depth=depth_limit))
    return joined(located.note, '\n'.join(lines))


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'


def descriptors():
    settings = state.SETTINGS.tools
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(list_dir, GROUP_LISTING, 'Содержимое папки: папки первыми, файлы с размерами; по умолчанию один уровень, '
             'глубже — деревом отступами.', 'What a folder holds: folders first, files with their sizes; one level by '
             'default, deeper as a tree by indentation.',
             (path,
              argument('files', 'показывать файлы', 'show files', optional=True, default=True),
              argument('folders', 'показывать папки', 'show folders', optional=True, default=True),
              argument('max_depth', 'сколько уровней показать, 1–64', 'how many levels to show, 1–64', optional=True,
                       default=settings.list_depth),
              argument('filter', 'маска имён файлов через «;» (например «*.py;*.md»); папки видны всегда',
                       'file name mask, «;»-separated (e.g. «*.py;*.md»); folders are always shown', optional=True),
              argument('max_entries', 'потолок числа записей', 'entry ceiling', optional=True,
                       default=settings.tree_max_entries),
              format_argument(), context_argument()), reading=True, contract=RESTART, compress=COMPRESS),
        tool(get_file_info, GROUP_LISTING, 'Сведения о файле: размер, даты, права и штамп для аргумента expect '
             'пишущих тулов.', 'File details: size, dates, mode and the stamp for the expect argument of the writing '
             'tools.', (path, format_argument(), context_argument()), reading=True, contract=RESTART),
        tool(get_directory_info, GROUP_LISTING, 'Сведения о папке: число элементов, даты, права.',
             'Folder details: number of entries, dates, mode.', (path, format_argument(), context_argument()), reading=True,
             contract=RESTART),
    )
