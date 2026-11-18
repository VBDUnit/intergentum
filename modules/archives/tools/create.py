# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`archive_create` (арх §7, v26.136): собрать архив из вложений и/или файлов и папок с диска — конвертером сборки модуля в
пуле воркеров (решение владельца 28.10, В1). Форматы записи библиотеки: zip (по умолчанию), tar, tar.gz, tar.bz2,
tar.xz и одиночные gz, bz2, xz.

Файлы с диска — публичной функцией модуля файлов `read_binary_file_pf_async` (одна дверь к файлам, ТЗ
`TZ_files_one_door.md` §5): настоящий файл — чанком, привязанным к файлу (в память не поднимается, конвертер читает
окнами). Место путей `paths` и `dest` судит распознаватель по праву агента на тул — своей проверки места у тула нет.
Папки обходятся актом `fs.dir.list`; символьная ссылка внутри папки
проходится, только если ведёт внутрь той же папки из `paths` (решение владельца 09.11: за то, что пропустил
распознаватель, обход не выходит), и каждая настоящая папка упаковывается один раз
(петли ссылок не ходят по кругу) — остальное называется в ответе. Имена членов проверяются до сборки (`scan_name`
либы, повторы): опасное или повторное имя — отказ текстом. Пусто `dest` — архив вложением к ответу; `dest` — файлом
на диске (публичная функция модуля файлов: временный файл и переименование). Снапшот: в ленту — рестарт, на диск — обрыв."""
from kernel.entities.identifiers import ChunkId, check_custom_tail, new_identifier_with_custom_tail
from kernel.tools import ToolArgument
from modules.archives import engine, state, texts
from modules.archives.effectors.pack import BY_FORMAT
from modules.archives.tools.common import (Refusal, argument_text, choice, descriptor, destination, effector, exists,
                                           flag, info, is_link, lines, list_dir, read_file, refusing, run_effector,
                                           within, write_file)
from modules.archives.tools.progress import Progress

SINGLE = ('gz', 'bz2', 'xz')


def _mtime(found):
    modified = getattr(found, 'mtime', None)
    return int(modified.timestamp()) if modified is not None else None


class _Walk:
    """Обход путей одного вызова: члены, пустые папки, уже упакованные настоящие папки, отложенные ссылки, не
    пройденные ссылки."""

    def __init__(self, progress):
        self.progress = progress
        self.items, self.dirs, self.seen, self.links, self.skipped = [], [], set(), [], []


async def _gather_path(path, arcname, walk, root):
    """Файл или папка с диска (`path` — канонический: ссылок в нём нет) → члены (`(имя, чанк, время)`) и пустые
    папки. `root` — канонический путь из `paths`, который пропустил распознаватель: за него обход не выходит.
    Символьные ссылки внутри папки откладываются (`_follow_links`): сначала обходится настоящее дерево, и настоящая
    папка попадает в архив под своим именем, а не под именем ссылки на неё. Настоящая папка — один раз на вызов."""
    await state.CTX.kernel_wait_world_resumed_async()
    found = await info(path)
    if not found.is_dir:
        chunk = await read_file(path)
        walk.items.append((arcname, chunk, _mtime(found)))
        walk.progress.show('create_prepare', done=len(walk.items))
        return
    if path in walk.seen:
        walk.skipped.append(arcname)
        return
    walk.seen.add(path)
    entries = await list_dir(path)
    if not entries:
        walk.dirs.append(arcname)
    for entry in sorted(entries, key=lambda item: item.name):
        child = path.rstrip('/\\') + '/' + entry.name
        name = arcname.rstrip('/') + '/' + entry.name
        if await is_link(child):
            walk.links.append((name, child, root))
            continue
        await _gather_path(child, name, walk, root)


async def _follow_links(walk):
    """Отложенные ссылки — по канонической цели, если та внутри своего корня из `paths` и (папка) ещё не упакована;
    иначе — имя в ответ. Каждая настоящая папка входит один раз, поэтому петля ссылок конечна."""
    while walk.links:
        name, link, root = walk.links.pop(0)
        target = await _link_target(link, root)
        if target is None:
            walk.skipped.append(name)
            continue
        await _gather_path(target, name, walk, root)


async def _link_target(link, root):
    """Каноническая цель ссылки, если она внутри `root` — пути из `paths`, который пропустил распознаватель (решение
    владельца 09.11); иначе (наружу, битая, петля развёртки) — `None`. Это не второй суд над аргументом: куда ведут
    ссылки ВНУТРИ папки, распознаватель не видит — без этой границы ссылка `x → /etc` упаковала бы `/etc` мимо права."""
    try:
        target = destination(link)
    except Refusal:
        return None
    if not within(target, root) or not await exists(target):
        return None
    return target


def _check_names(items, dirs):
    """Имена членов и пустых папок до сборки — как их проверит библиотека (`scan_name`, повтор имени файла): опасное
    или повторное — отказ текстом, а не ошибка тула."""
    for name in dirs:
        _check_name(name)
    taken = set()
    for name, _chunk, _time in items:
        _check_name(name)
        safe = engine.safe_name(name)
        if safe in taken:
            raise Refusal(texts.text('duplicate_name', name=safe))
        taken.add(safe)


def _check_name(name):
    code = engine.unsafe_reason(name)
    if code is not None:
        raise Refusal(texts.text('bad_name', name=name, reason=texts.reason(code)))


def _name_of(stem, fmt):
    return stem + ('.tar' if fmt.startswith('tar.') else '')


@refusing
async def archive_create(files=None, paths='', names='', format=None, dest='', overwrite=None):
    fmt = choice(format or state.SETTINGS.create.default_format, 'format', tuple(BY_FORMAT))
    sources = lines(paths)
    if not files and not sources:
        raise Refusal(texts.text('nothing_to_pack'))
    given = lines(names)
    total = len(files or ()) + len(sources)
    if given and len(given) != total:
        raise Refusal(texts.text('names_count', names=len(given), count=total))
    to_disk = (dest or '').strip()
    target = destination(to_disk) if to_disk else None
    progress = Progress()
    walk = _Walk(progress)
    for index, chunk in enumerate(files or ()):
        walk.items.append((given[index] if given else chunk.visible_name, chunk, None))
    places = [destination(source) for source in sources]       # все пути — до чтения: негодный — отказ сразу
    for offset, (source, path) in enumerate(zip(sources, places)):
        if not await exists(path):
            raise Refusal(texts.text('no_path', path=source))
        arcname = given[len(files or ()) + offset] if given else path.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
        await _gather_path(path, arcname, walk, path)
    await _follow_links(walk)
    items, dirs = walk.items, walk.dirs
    if not items:
        raise Refusal(texts.text('nothing_to_pack'))
    if fmt in SINGLE and (len(items) != 1 or dirs):
        raise Refusal(texts.text('one_member', format=fmt, count=len(items) + len(dirs)))
    _check_names(items, dirs)
    part, _hint, _extension = BY_FORMAT[fmt]
    stem = engine.split_name(items[0][0])[0] if len(items) == 1 and not dirs else 'archive'
    name = _name_of(stem, fmt)
    try:
        check_custom_tail(name)                 # имя, негодное в хвост (арх 005), — архив без своего имени
    except ValueError:
        identifier = ''
    else:
        identifier = new_identifier_with_custom_tail(ChunkId, name).value
    chunks = [chunk for _name, chunk, _mtime_value in items]
    progress.show('create_pack', stage=True, count=len(items))
    made = await run_effector(chunks[0], effector(f'converter_pack_{part}'), chunks, {
        'names': [name for name, _chunk, _time in items], 'mtimes': [mtime for _n, _c, mtime in items],
        'dirs': dirs, 'identifier': identifier})
    skipped = ('\n' + texts.text('skipped_links', names=', '.join(walk.skipped))) if walk.skipped else ''
    if target is None:
        return texts.text('created_feed', format=fmt, count=len(items), size=made.size) + skipped, made
    write_over = flag(overwrite, 'overwrite', state.SETTINGS.extract.default_overwrite)
    await state.CTX.kernel_wait_world_resumed_async()
    progress.show('create_write', stage=True)
    try:
        await write_file(made, target, write_over)
    except FileExistsError:
        raise Refusal(texts.text('exists', dest=target)) from None
    return texts.text('created_disk', format=fmt, dest=target, count=len(items), size=made.size) + skipped


def tools(settings):
    return (
        (descriptor('archive_create', {
            'ru': 'Собрать архив из вложений (files) и/или файлов и папок с диска (paths — по одному пути на строку, '
                  'от рабочей папки; папка — со всем содержимым). names — имена внутри архива по одному на строку, '
                  'в порядке files, затем paths; пусто — имена файлов. format — zip (по умолчанию), tar, tar.gz, '
                  'tar.bz2, tar.xz; gz, bz2 и xz сжимают ровно один файл. rar и 7z не создаются. Без dest архив '
                  'приходит вложением к ответу; dest — путь файла на диске.',
            'en': 'Build an archive from attachments (files) and/or files and folders on disk (paths — one path per '
                  'line, relative to the working folder; a folder goes with all its contents). names are the names '
                  'inside the archive, one per line, in the order of files, then paths; empty means the file names. '
                  'format is zip (the default), tar, tar.gz, tar.bz2, tar.xz; gz, bz2 and xz compress exactly one '
                  'file. rar and 7z are not created. Without dest the archive comes back as an attachment; dest is a '
                  'file path on disk.'},
            (ToolArgument('files', 'chunks', argument_text('вложения, которые упаковать', 'attachments to pack'),
                          optional=True),
             ToolArgument('paths', 'text', argument_text('файлы и папки с диска, по одному на строку',
                                                         'files and folders on disk, one per line'),
                          optional=True, default=''),
             ToolArgument('names', 'text', argument_text('имена внутри архива, по одному на строку',
                                                         'names inside the archive, one per line'),
                          optional=True, default=''),
             ToolArgument('format', 'text', argument_text('zip, tar, tar.gz, tar.bz2, tar.xz, gz, bz2 или xz',
                                                          'zip, tar, tar.gz, tar.bz2, tar.xz, gz, bz2 or xz'),
                          optional=True, default=settings.create.default_format),
             ToolArgument('dest', 'text', argument_text('путь файла архива на диске; пусто — вложением',
                                                        'the archive file path on disk; empty — an attachment'),
                          optional=True, default=''),
             ToolArgument('overwrite', 'text', argument_text('true — перезаписать существующий файл dest',
                                                             'true overwrites an existing dest file'),
                          optional=True, default=settings.extract.default_overwrite))), archive_create),
    )
