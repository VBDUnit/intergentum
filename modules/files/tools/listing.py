# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы листинга (арх §7, группа `file_listing`): `list_dir` (ТЗ «Порядок 04.11» §1 — вместо `list_files`,
`list_directories`, `directory_tree`), `get_file_info`, `get_directory_info`. Листающие попадают в путь нечётко (вид `READ`), проверяющие существование —
нет (вид `EXISTING`: «не найден; похожие»). Все — РЕСТАРТ после загрузки снимка (чтение факта). У всех — `format`:
`yaml` — ответ данными (решение архитектора 27.10), ключи — `path`, `note` (если путь угадан), дальше по тулу."""
import contextlib
import heapq
import stat

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message

from modules.files import globbing, state, texts, tree_scan
from modules.files.acts.listing import ASYNC_NAME
from modules.files.tools import paths
from modules.files.tools.common import (FORMAT_YAML, GROUP_LISTING, RESTART, argument, as_bool, as_format, as_int,
                                        context_argument, data_answer, format_argument, joined, refuse, tool)
from modules.files.tools.textfile import entries as folder_entries
from modules.files.tools.textfile import info as file_info
from modules.files.tools.textfile import moment
from modules.files.tools.textfile import stamp

COMPRESS = 'Из содержимого {{path}} оставь только то, что нужно для: {{context}}'


class _ListingTrace:
    """Локальная диагностика одного вызова; состояние не разделяется между активностями.

    BEGIN без END обозначает незавершённый шаг. Итог тула по-прежнему возвращается телом,
    поэтому служебные сообщения не заменяют ответ. Время — грубое рабочее время ядра.
    """

    def __init__(self):
        self.enabled = state.SETTINGS.tools.list_debug
        self.sequence = 0
        if self.enabled:
            self.activity = state.CTX.kernel_get_current_activity_atomic()
            self.watch = state.CTX.kernel_create_stopwatch_atomic()

    def note(self, event, **fields):
        if not self.enabled:
            return
        self.sequence += 1
        details = ' '.join(f'{key}={value!r}' for key, value in fields.items())
        text = f'[list_dir #{self.sequence} +{self.watch.elapsed:.3f}s] {event} {details}'
        state.CTX.kernel_add_message_atomic(self.activity.id, Message((TextChunk(text),), author=self.activity.id))

    @contextlib.contextmanager
    def step(self, event, **fields):
        self.note('BEGIN ' + event, **fields)
        yield
        self.note('END ' + event, **fields)


def _case_sensitive():
    return state.PLATFORM not in ('win32', 'darwin')


async def _folder(path_text, trace):
    with trace.step('resolve', path=path_text):
        located = await paths.locate_async(path_text, paths.READ)
        trace.note('resolved', path=located.path)
    with trace.step('root_info', path=located.path):
        found = await file_info(located.path)
    if found is not None and not found.is_dir:
        raise refuse('not_a_dir', path=located.path)
    return located


async def _rows(folder, entries, trace):
    """Записи папки для ответа данными (письмо сессии gui 30.10): имя целиком, вид как в кадре дерева (`d` / `f` /
    `l`), размер, даты, флаги, путь, который примут тулы, и номер записи дерева файлов (`None` — записи в дереве нет:
    вне рабочей папки и публичных дисков или папка не взята в модель потолком). Даты и права — сведениями о каждой
    записи; запись исчезла между перечнем и сведениями — без них."""
    from modules.files import tree_model
    rows = []
    for entry in entries:
        child = folder.rstrip('/') + '/' + entry.name
        found = await _entry_info(child, trace)
        flags = tree_scan.entry_flags(entry.name, found.mode if found is not None else None)
        rows.append({'name': entry.name, 'kind': tree_scan.entry_kind(entry) or tree_model.LINK,
                     'size': found.size if found is not None else entry.size,
                     'modified': moment(found.modified if found is not None else entry.modified),
                     'created': moment(found.created if found is not None else None),
                     'hidden': bool(flags & tree_model.FLAG_HIDDEN), 'readonly': bool(flags & tree_model.FLAG_READONLY),
                     'id': tree_scan.entry_id_of(child), 'path': child})
    return rows


async def _entry_info(path, trace):
    with trace.step('entry_info', path=path):
        try:
            found = await file_info(path)
        except OSError as error:
            trace.note('entry_info_unavailable', path=path, error=str(error))
            found = None
        return found                            # исчезла или недоступна: имя видно, подробностей нет


def _mode(value):
    return stat.filemode(value) if isinstance(value, int) else '?'


async def get_file_info(path, format=None, context=None):
    form = as_format(format)
    located = await paths.locate_async(path, paths.EXISTING)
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
    located = await paths.locate_async(path, paths.EXISTING)
    found = await file_info(located.path)
    if not found.is_dir:
        raise refuse('not_a_dir', path=located.path)
    count = len(await folder_entries(located.path))
    if form == FORMAT_YAML:
        return data_answer(located, count=count, modified=moment(found.modified), created=moment(found.created),
                     mode=_mode(found.mode))
    return texts.text('dir_info', path=located.path, count=count, modified=moment(found.modified),
                      created=moment(found.created), mode=_mode(found.mode))


async def _limited_entries(folder, trace, *, files, folders, patterns, file_limit, folder_limit):
    """Сначала имена/виды, затем ограниченная выборка; размеры здесь не запрашиваются.

    Счётчики — все непосредственные дети до фильтра. Лимиты — только подходящие к показу записи.
    nsmallest хранит ограниченную выборку, а не сортирует целиком многотысячный каталог.
    """
    with trace.step('enumerate', path=folder):
        try:
            listed = (await state.CTX.kernel_get_act_atomic(ASYNC_NAME).run_async(folder)).value
        except (PermissionError, FileNotFoundError, NotADirectoryError) as error:
            trace.note('enumerate_unavailable', path=folder, error=str(error))
            return (), {}
        trace.note('enumerated', path=folder, count=len(listed))
    if any(entry.name == tree_scan.DESCRIPTOR for entry in listed):
        with trace.step('descriptor', path=folder):
            mark = await tree_scan.folder_mark(folder)
            trace.note('descriptor_value', path=folder, sealed=mark.sealed)
        if mark.sealed:
            file_limit = min(file_limit, state.SETTINGS.tools.sealed_max_files_per_folder)
            folder_limit = min(folder_limit, state.SETTINGS.tools.sealed_max_folders_per_folder)
    trace.note('BEGIN select', path=folder, file_limit=file_limit, folder_limit=folder_limit)
    dirs = [entry for entry in listed if entry.is_dir]
    matches = [entry for entry in listed if not entry.is_dir and files and
               globbing.any_matches(entry.name, patterns, _case_sensitive())]
    key = lambda entry: (entry.name.casefold(), entry.name)
    selected = heapq.nsmallest(folder_limit, dirs, key=key) if folders else []
    selected += heapq.nsmallest(file_limit, matches, key=key)
    files_cut = len(matches) > file_limit
    folders_cut = folders and len(dirs) > folder_limit
    limits = ({'total_files': len(listed) - len(dirs), 'total_folders': len(dirs),
               'files_cut': files_cut, 'folders_cut': folders_cut} if files_cut or folders_cut else {})
    trace.note('END select', path=folder, selected=len(selected), total_files=len(listed) - len(dirs),
               total_folders=len(dirs), file_limit=file_limit, folder_limit=folder_limit)
    return selected, limits


def _folder_summary(lines, limits, depth):
    if limits:
        indent = '  ' * (depth - 1)
        lines.extend((indent + '...', indent + texts.text('listing_totals',
                     files=limits['total_files'], folders=limits['total_folders'])))


async def list_dir(path, files=None, folders=None, max_depth=None, filter=None, max_entries=None, format=None,
                   context=None, max_files_per_folder=None, max_folders_per_folder=None):
    """Содержимое папки (ТЗ «Порядок 04.11» §1): один тул вместо прежних трёх. Обход в глубину стеком итераторов,
    каждая папка — сразу под своей строкой, отступ — по уровню; файлы — с размером. По умолчанию один уровень
    (`[tools].list_depth`); потолки глубины и числа записей оглашаются в конце. `format=yaml` — записи `_rows`
    вложенными списками `entries` (папка на потолке глубины — без `entries`), потолки — `cut_at` / `depth_limit`."""
    trace = _ListingTrace()
    trace.note('start', path=path, files=files, folders=folders, max_depth=max_depth, filter=filter,
               max_entries=max_entries, format=format, max_files_per_folder=max_files_per_folder,
               max_folders_per_folder=max_folders_per_folder)
    form = as_format(format)
    settings = state.SETTINGS.tools
    want_files = as_bool('files', files) if files is not None else True
    want_folders = as_bool('folders', folders) if folders is not None else True
    depth_limit = as_int('max_depth', max_depth if max_depth is not None else settings.list_depth, low=1, high=64)
    entry_limit = as_int('max_entries', max_entries if max_entries is not None else settings.tree_max_entries, low=1)
    if not want_files and not want_folders:
        raise refuse('list_nothing_asked')
    patterns = globbing.split_patterns(filter or settings.list_filter) or ('*',)
    located = await _folder(path, trace)
    file_limit = as_int('max_files_per_folder', max_files_per_folder if max_files_per_folder is not None
                        else settings.max_files_per_folder, low=1)
    folder_limit = as_int('max_folders_per_folder', max_folders_per_folder if max_folders_per_folder is not None
                          else settings.max_folders_per_folder, low=1)
    selection = dict(files=want_files, folders=want_folders, patterns=patterns,
                     file_limit=file_limit, folder_limit=folder_limit)
    trace.note('effective_options', max_depth=depth_limit, max_entries=entry_limit, format=form,
               **selection)
    lines = []
    root = []
    count = 0
    cut = deep = False
    trace.note('enter', path=located.path, depth=1, stack_size=1)
    listed, root_limits = await _limited_entries(located.path, trace, **selection)
    stack = [(iter(listed), located.path.rstrip('/'), 1, root, root_limits)]
    while stack:
        iterator, folder, depth, children, folder_limits = stack[-1]
        entry = next(iterator, None)
        if entry is None:
            _folder_summary(lines, folder_limits, depth)
            trace.note('leave', path=folder, depth=depth, stack_size=len(stack))
            stack.pop()
            continue
        if count >= entry_limit:
            cut = True
            break
        count += 1
        trace.note('entry', path=folder + '/' + entry.name, depth=depth, stack_size=len(stack), count=count)
        if form == FORMAT_YAML:
            node = (await _rows(folder, (entry,), trace))[0]
            children.append(node)
            size_value = node['size']
        else:
            found = await _entry_info(folder + '/' + entry.name, trace) if not entry.is_dir else None
            size_value = found.size if found is not None else entry.size
        size = '' if entry.is_dir or size_value is None else f'  ({size_value} B)'
        lines.append('  ' * (depth - 1) + entry.name + ('/' if entry.is_dir else '') + size)
        if entry.is_dir:
            if depth < depth_limit:
                if count >= entry_limit:
                    cut = True
                    break                              # не читаем папку, если уже нечего показывать
                child = folder + '/' + entry.name
                nested = []
                trace.note('enter', path=child, depth=depth + 1, stack_size=len(stack) + 1)
                listed, limits = await _limited_entries(child, trace, **selection)
                if form == FORMAT_YAML:
                    node['entries'] = nested
                    node.update(limits)
                stack.append((iter(listed), child, depth + 1, nested, limits))
            else:
                deep = True
    trace.note('walk_done', count=count, cut=cut, depth_limit_reached=deep, stack_size=len(stack))
    if cut:
        for _iterator, _folder_path, depth, _children, folder_limits in reversed(stack):
            _folder_summary(lines, folder_limits, depth)
    if form == FORMAT_YAML:
        limits = {'cut_at': entry_limit} if cut else {'depth_limit': depth_limit} if deep else {}
        with trace.step('result', format=form, count=count):
            result = data_answer(located, entries=root, **root_limits, **limits)
        return result
    if not lines:
        with trace.step('result', format=form, count=count):
            result = joined(texts.text('listing_empty', path=located.path))
        return result
    lines.insert(0, texts.text('listing_header', path=located.path, count=count))
    if cut:
        lines.append(texts.text('tree_cut', limit=entry_limit))
    elif deep:
        lines.append(texts.text('tree_deep', depth=depth_limit))
    with trace.step('result', format=form, count=count):
        result = joined('\n'.join(lines))
    return result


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
              argument('max_files_per_folder', 'максимум файлов в каждой папке', 'maximum files per folder',
                       optional=True, default=settings.max_files_per_folder),
              argument('max_folders_per_folder', 'максимум подпапок в каждой папке; скрытые не обходятся',
                       'maximum subfolders per folder; omitted ones are not traversed',
                       optional=True, default=settings.max_folders_per_folder),
              format_argument(), context_argument()), reading=True, contract=RESTART, compress=COMPRESS),
        tool(get_file_info, GROUP_LISTING, 'Сведения о файле: размер, даты, права и штамп для аргумента expect '
             'пишущих тулов.', 'File details: size, dates, mode and the stamp for the expect argument of the writing '
             'tools.', (path, format_argument(), context_argument()), reading=True, contract=RESTART),
        tool(get_directory_info, GROUP_LISTING, 'Сведения о папке: число элементов, даты, права.',
             'Folder details: number of entries, dates, mode.', (path, format_argument(), context_argument()), reading=True,
             contract=RESTART),
    )
