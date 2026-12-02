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
from modules.files.tools import listing_output, paths
from modules.files.tools.common import (FORMAT_YAML, GROUP_LISTING, RESTART, Refusal, argument, as_format, as_int,
                                        context_argument, data_answer, format_argument, refuse, tool)
from modules.files.tools.textfile import entries as folder_entries
from modules.files.tools.textfile import info as file_info
from modules.files.tools.textfile import moment
from modules.files.tools.textfile import stamp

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
    return texts.text('file_info', path=located.path, size=found.size, modified=moment(found.modified, timespec='seconds'),
                      created=moment(found.created, timespec='seconds'), mode=_mode(found.mode),
                      stamp=stamp(found, located.path))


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
    return texts.text('dir_info', path=located.path, count=count, modified=moment(found.modified, timespec='seconds'),
                      created=moment(found.created, timespec='seconds'), mode=_mode(found.mode))


def _filter(value):
    """Директивы — только целые элементы в ??…??; похожие имена остаются обычными масками."""
    selectors = {'only_dirs': 'dirs', 'only_dir': 'dirs', 'dirs_only': 'dirs', 'dir_only': 'dirs',
                 'only_directories': 'dirs', 'only_directory': 'dirs', 'directories_only': 'dirs',
                 'directory_only': 'dirs', 'only_folders': 'dirs', 'only_folder': 'dirs',
                 'folders_only': 'dirs', 'folder_only': 'dirs', 'only_files': 'files', 'only_file': 'files',
                 'files_only': 'files', 'file_only': 'files'}
    chosen = set()
    patterns = []
    for piece in globbing.split_patterns(value):
        selector = selectors.get(piece[2:-2].casefold()) if piece.startswith('??') and piece.endswith('??') else None
        if selector is not None:
            chosen.add(selector)
        else:
            patterns.append(piece)
    if len(chosen) > 1:
        raise refuse('listing_filter_conflict')
    return next(iter(chosen), 'both'), tuple(patterns) or ('*',)


async def _limited_entries(folder, trace, *, mode, patterns, limit, descend, respect_search_excludes):
    """Сначала имена/виды, затем ограниченная выборка; размеры здесь не запрашиваются.

    Счётчики — все непосредственные дети до фильтра. Лимиты — только подходящие к показу записи.
    nsmallest хранит ограниченную выборку, а не сортирует целиком многотысячный каталог.
    """
    mark = None
    if respect_search_excludes:
        with trace.step('descriptor', path=folder):
            mark = await tree_scan.folder_mark(folder)
        if mark.exclude_from_file_search:
            trace.note('excluded_from_search', path=folder)
            return (), {'search_excluded': True}
    with trace.step('enumerate', path=folder):
        try:
            listed = (await state.CTX.kernel_get_act_atomic(ASYNC_NAME).run_async(folder)).value
        except (PermissionError, FileNotFoundError, NotADirectoryError) as error:
            trace.note('enumerate_unavailable', path=folder, error=str(error))
            return (), dict(total_files=0, total_folders=0, files_cut=False, folders_cut=False)
        trace.note('enumerated', path=folder, count=len(listed))
    file_limit = folder_limit = limit
    if mark is None and any(entry.name == tree_scan.DESCRIPTOR for entry in listed):
        with trace.step('descriptor', path=folder):
            mark = await tree_scan.folder_mark(folder)
    if mark is not None:
        trace.note('descriptor_value', path=folder, sealed=mark.sealed)
        if mark.sealed:
            file_limit = min(file_limit, state.SETTINGS.tools.sealed_max_files_per_folder)
            folder_limit = min(folder_limit, state.SETTINGS.tools.sealed_max_folders_per_folder)
    trace.note('BEGIN select', path=folder, file_limit=file_limit, folder_limit=folder_limit)
    dirs = [entry for entry in listed if entry.is_dir]
    matches = [entry for entry in listed if not entry.is_dir and mode != 'dirs' and
               globbing.any_matches(entry.name, patterns, _case_sensitive())]
    visible_dirs = {entry.name for entry in dirs if mode != 'files' and
                    globbing.any_matches(entry.name, patterns, _case_sensitive())}
    candidates = [entry for entry in dirs if entry.name in visible_dirs or descend]
    key = lambda entry: (entry.name.casefold(), entry.name)
    selected = [(entry, entry.name in visible_dirs) for entry in heapq.nsmallest(folder_limit, candidates, key=key)]
    selected += [(entry, True) for entry in heapq.nsmallest(file_limit, matches, key=key)]
    files_cut = len(matches) > file_limit
    folders_cut = len(candidates) > folder_limit
    limits = dict(total_files=len(listed) - len(dirs), total_folders=len(dirs),
                  files_cut=files_cut, folders_cut=folders_cut)
    trace.note('END select', path=folder, selected=len(selected), total_files=len(listed) - len(dirs),
               total_folders=len(dirs), file_limit=file_limit, folder_limit=folder_limit)
    return selected, limits


async def list_dir(path, filter=None, max_depth=None, max_lines=None, max_line_length=None, format=None):
    """Один ограниченный обход для текста и YAML. Скрытые папки проходят только как маршрут к совпадениям.

    Полные пути используются при всех операциях; ограничение представления применяется только при возврате.
    Бюджет текста включает заголовок и предупреждение. YAML ограничивает число записей, не строки сериализации.
    """
    trace = _ListingTrace()
    trace.note('start', path=path, max_depth=max_depth, filter=filter, max_lines=max_lines,
               max_line_length=max_line_length, format=format)
    form = as_format(format)
    settings = state.SETTINGS.tools
    depth_limit = as_int('max_depth', max_depth if max_depth is not None else settings.list_depth, low=1, high=64)
    line_limit = as_int('max_lines', max_lines if max_lines is not None else settings.list_max_lines, low=1,
                        high=10 ** 6)
    width = as_int('max_line_length', max_line_length if max_line_length is not None
                   else settings.list_max_line_length, low=64, high=10 ** 6)
    if form == FORMAT_YAML and width < 4 * depth_limit + 40:
        raise refuse('listing_width_depth', width=width, depth=depth_limit, minimum=4 * depth_limit + 40)
    mode, patterns = _filter(filter if filter is not None else settings.list_filter)
    located = await _folder(path, trace)
    selection = dict(mode=mode, patterns=patterns, limit=line_limit)
    entry_limit = line_limit if form == FORMAT_YAML else max(0, line_limit - 2)
    trace.note('effective_options', max_depth=depth_limit, max_lines=line_limit, max_line_length=width,
               format=form, **selection)
    lines = []
    root = []
    count = 0
    cut = deep = partial = False
    visited = 0
    # Невидимые папки не должны создавать неограниченную работу без единой строки результата.
    visit_limit = line_limit * depth_limit
    trace.note('enter', path=located.path, depth=1, stack_size=1)
    recursive = depth_limit > 1
    respect_search_excludes = settings.respect_search_excludes
    listed, root_limits = await _limited_entries(located.path, trace, descend=recursive,
                                                 respect_search_excludes=recursive and respect_search_excludes,
                                                 **selection)
    if root_limits.get('search_excluded'):
        with trace.step('result', format=form, count=0):
            if form == FORMAT_YAML:
                return listing_output.yaml_answer(dict(path=located.path, entries=[], **root_limits), width)
            return listing_output.text_line(texts.text('listing_search_excluded_root', path=located.path), width)
    stack = [(iter(listed), located.path.rstrip('/'), 1, root, root_limits, False)]
    while stack:
        iterator, folder, depth, children, folder_limits, collapsed = stack[-1]
        entry = next(iterator, None)
        if entry is None:
            if folder_limits['files_cut'] or folder_limits['folders_cut']:
                partial = True
                if form != FORMAT_YAML and len(lines) < entry_limit:
                    lines.append('  ' * (depth - 1) + '... ' + texts.text('listing_totals',
                                 files=folder_limits['total_files'], folders=folder_limits['total_folders']))
            trace.note('leave', path=folder, depth=depth, stack_size=len(stack))
            stack.pop()
            continue
        entry, visible = entry
        if (visible and (count >= entry_limit or (form != FORMAT_YAML and len(lines) >= entry_limit))) or \
                visited >= visit_limit:
            cut = True
            break
        visited += 1
        if visible:
            count += 1
        trace.note('entry', path=folder + '/' + entry.name, depth=depth, stack_size=len(stack), count=count)
        if visible and form == FORMAT_YAML:
            node = (await _rows(folder, (entry,), trace))[0]
            children.append(node)
            size_value = node['size']
        elif visible:
            found = await _entry_info(folder + '/' + entry.name, trace) if not entry.is_dir else None
            size_value = found.size if found is not None else entry.size
        if visible and form != FORMAT_YAML:
            size = '' if entry.is_dir or size_value is None else f'  ({size_value} B)'
            name = (folder + '/' + entry.name)[len(located.path.rstrip('/')) + 1:] if collapsed else entry.name
            lines.append('  ' * (depth - 1) + name + ('/' if entry.is_dir else '') + size)
        if entry.is_dir:
            if depth < depth_limit:
                if count >= entry_limit:
                    cut = True
                    break                              # не читаем папку, если уже нечего показывать
                child = folder + '/' + entry.name
                nested = []
                trace.note('enter', path=child, depth=depth + 1, stack_size=len(stack) + 1)
                listed, limits = await _limited_entries(child, trace, descend=depth + 1 < depth_limit,
                                                        respect_search_excludes=respect_search_excludes, **selection)
                if limits.get('search_excluded'):
                    if visible and form == FORMAT_YAML:
                        node.update(limits)
                    elif visible:
                        lines[-1] += '  ' + texts.text('listing_search_excluded')
                    continue
                if form == FORMAT_YAML and visible:
                    node['entries'] = nested
                    node.update(limits)
                elif form == FORMAT_YAML:
                    nested = children
                partial |= limits['files_cut'] or limits['folders_cut']
                stack.append((iter(listed), child, depth + 1, nested, limits, not visible))
            else:
                deep = True
    trace.note('walk_done', count=count, cut=cut, depth_limit_reached=deep, stack_size=len(stack))
    partial |= root_limits['files_cut'] or root_limits['folders_cut']
    partial |= cut
    if form == FORMAT_YAML:
        limits = {'cut_at': line_limit} if cut else {'depth_limit': depth_limit} if deep else {}
        with trace.step('result', format=form, count=count):
            result = listing_output.yaml_answer(dict(path=located.path, entries=root, **root_limits,
                                                     **limits, partial=partial), width)
        return result
    header = texts.text('listing_header' if lines else 'listing_empty', path=located.path, count=count)
    partial_text = texts.text('listing_partial', limit=line_limit) + ' ' + texts.text(
        'listing_totals', files=root_limits['total_files'], folders=root_limits['total_folders'])
    lines.insert(0, header)
    if partial:
        lines.append(partial_text)
    elif deep:
        lines.append(texts.text('tree_deep', depth=depth_limit))
    if any(listing_output.CLAMP_MARKER in listing_output.text_line(line, width) for line in lines):
        if not partial and not deep:
            lines.append(texts.text('listing_clamped'))
    if len(lines) > line_limit:
        lines = lines[:max(0, line_limit - 1)] + [partial_text]
    with trace.step('result', format=form, count=count):
        result = '\n'.join(listing_output.text_line(line, width) for line in lines)
    return result


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'


def _refusal_answer(answer, arguments):
    """Те же бюджеты у отказа; невалидный аргумент бюджета не мешает объяснить сам отказ с умолчанием."""
    settings = state.SETTINGS.tools
    limits = []
    for name, default, low in (('max_lines', settings.list_max_lines, 1),
                                ('max_line_length', settings.list_max_line_length, 64)):
        try:
            value = arguments.get(name)
            limits.append(as_int(name, default if value is None else value, low=low, high=10 ** 6))
        except Refusal:
            limits.append(default)
    lines, width = limits
    if str(arguments.get('format')).strip().casefold() == FORMAT_YAML:
        data = state.CTX.kernel_load_yaml_non_atomic(answer)
        return listing_output.yaml_answer(data, width)
    parts = answer.splitlines()
    if len(parts) > lines:
        parts = parts[:lines - 1] + [texts.text('listing_partial', limit=lines)]
    return '\n'.join(listing_output.text_line(part, width) for part in parts)


def descriptors():
    settings = state.SETTINGS.tools
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(list_dir, GROUP_LISTING, 'Содержимое папки: папки первыми, файлы с размерами; по умолчанию один уровень, '
             'глубже — деревом. По умолчанию рекурсия пропускает папки, исключённые через .folder.toml. '
             'Неполный список — уточни path/filter. Путь с ...[*path_was_clamped*]... сокращён: '
             'не передавай его другим тулам.', 'List a folder: folders first, files with sizes; one level by default, '
             'deeper as a tree. By default, recursion skips folders excluded through .folder.toml. '
             'For a partial listing narrow path/filter. Paths with ...[*path_was_clamped*]... '
             'are abbreviated: do not pass them to other tools.',
             (path,
              argument('filter', 'маски имён через «;»; ??only_dirs?? — только папки, ??only_files?? — только файлы '
                       '(например seq_*;??only_dirs??). Без масок — все имена.',
                       'name masks separated by «;»; ??only_dirs?? — folders only, ??only_files?? — files only '
                       '(e.g. seq_*;??only_dirs??). No masks means all names.', optional=True,
                       default=settings.list_filter),
              argument('max_depth', 'сколько уровней показать, 1–64', 'how many levels to show, 1–64', optional=True,
                       default=settings.list_depth),
              argument('max_lines', 'предел строк ответа, для YAML — числа записей (1–1000000). При пропуске '
                       'действует настройка модуля.', 'Answer line limit, or entry count for YAML (1–1000000). '
                       'Omit to use the module setting.', optional=True),
              argument('max_line_length', 'предел длины строки с маркером сокращения (64–1000000); YAML учитывает '
                       'также отступы и экранирование', 'line length ceiling including the clamp marker (64–1000000); '
                       'YAML also accounts for indentation and escaping', optional=True,
                       default=settings.list_max_line_length),
              format_argument()), reading=True, contract=RESTART, refusal_render=_refusal_answer),
        tool(get_file_info, GROUP_LISTING, 'Сведения о файле: размер, даты, права и штамп для аргумента expect '
             'пишущих тулов.', 'File details: size, dates, mode and the stamp for the expect argument of the writing '
             'tools.', (path, format_argument(), context_argument()), reading=True, contract=RESTART),
        tool(get_directory_info, GROUP_LISTING, 'Сведения о папке: число элементов, даты, права.',
             'Folder details: number of entries, dates, mode.', (path, format_argument(), context_argument()), reading=True,
             contract=RESTART),
    )
