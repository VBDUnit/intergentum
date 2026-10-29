# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`archive_create` (арх §7, v26.136): собрать архив из вложений и/или файлов и папок с диска — конвертером сборки модуля в
пуле воркеров (решение владельца 28.10, В1). Форматы записи библиотеки: zip (по умолчанию), tar, tar.gz, tar.bz2,
tar.xz и одиночные gz, bz2, xz.

Файлы с диска — чанками, привязанными к файлу (`kernel_create_binary_chunk_from_file_async(..., want_cold=True)`):
в память не поднимаются, конвертер читает их окнами. Папки обходятся актом `fs.dir.list`. Пусто `dest` — архив
вложением к ответу; `dest` — файлом на диске (потоковые акты, временный файл и переименование). Снапшот: в ленту —
рестарт, на диск — обрыв."""
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.tools import ToolArgument
from modules.archives import engine, state, texts
from modules.archives.effectors.pack import BY_FORMAT
from modules.archives.tools.common import (Refusal, argument_text, choice, descriptor, destination, effector, exists,
                                           file_chunk, flag, info, lines, list_dir, refusing, run_effector,
                                           write_chunk)

SINGLE = ('gz', 'bz2', 'xz')


def _mtime(found):
    modified = getattr(found, 'mtime', None)
    return int(modified.timestamp()) if modified is not None else None


async def _gather_path(path, arcname, items, dirs):
    """Файл или папка с диска → члены (`(имя, чанк, время)`) и пустые папки."""
    found = await info(path)
    if not found.is_dir:
        chunk = await file_chunk(path, engine.split_name(arcname)[1] or 'bin')
        items.append((arcname, chunk, _mtime(found)))
        return
    entries = await list_dir(path)
    if not entries:
        dirs.append(arcname)
    for entry in sorted(entries, key=lambda item: item.name):
        child = path.rstrip('/\\') + '/' + entry.name
        await _gather_path(child, arcname.rstrip('/') + '/' + entry.name, items, dirs)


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
    items, dirs = [], []
    for index, chunk in enumerate(files or ()):
        items.append((given[index] if given else chunk.visible_name, chunk, None))
    for offset, source in enumerate(sources):
        path = destination(source)
        if not await exists(path):
            raise Refusal(texts.text('no_path', path=source))
        arcname = given[len(files or ()) + offset] if given else path.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
        await _gather_path(path, arcname, items, dirs)
    if not items:
        raise Refusal(texts.text('nothing_to_pack'))
    if fmt in SINGLE and (len(items) != 1 or dirs):
        raise Refusal(texts.text('one_member', format=fmt, count=len(items) + len(dirs)))
    part, _hint, _extension = BY_FORMAT[fmt]
    stem = engine.split_name(items[0][0])[0] if len(items) == 1 and not dirs else 'archive'
    try:
        identifier = new_identifier_with_custom_tail(ChunkId, _name_of(stem, fmt)).value
    except ValueError:
        identifier = ''
    chunks = [chunk for _name, chunk, _mtime_value in items]
    made = await run_effector(chunks[0], effector(f'converter_pack_{part}'), chunks, {
        'names': [name for name, _chunk, _time in items], 'mtimes': [mtime for _n, _c, mtime in items],
        'dirs': dirs, 'identifier': identifier})
    to_disk = (dest or '').strip()
    if not to_disk:
        return texts.text('created_feed', format=fmt, count=len(items), size=made.size), made
    target = destination(to_disk)
    write_over = flag(overwrite, 'overwrite', state.SETTINGS.extract.default_overwrite)
    try:
        await write_chunk(made, target, write_over)
    except FileExistsError:
        raise Refusal(texts.text('exists', dest=target)) from None
    return texts.text('created_disk', format=fmt, dest=target, count=len(items), size=made.size)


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
