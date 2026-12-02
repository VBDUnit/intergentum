# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись ZIP во временный файл модуля-вызывающего. Потоки файлов принадлежат актам ФС."""
from contextlib import asynccontextmanager
import sys

from sync.threads import run_blocking_joined

from modules.archives import state
from modules.archives.lib import archivelib

FUNCTION = 'archives_write_zip_async'
WINDOW = 1 << 20
DEFLATE_POOL_THRESHOLD = 64 * 1024


class Output:
    def __init__(self):
        self.parts = []

    def write(self, data):
        self.parts.append(data)

    def take(self):
        parts, self.parts = self.parts, []
        return b''.join(parts)


async def _act(name, *args):
    return (await state.CTX.kernel_get_act_atomic(name).run_async(*args)).value


async def _flush(output, target):
    data = output.take()
    if data:
        written = await _act('fs.binary.stream_write.next', target, data)
        if written != len(data):
            raise OSError('неполная запись порции ZIP')
    return len(data)


@asynccontextmanager
async def _compressed_member(member):
    write = member.__enter__()

    def alive():
        return state.CTX is not None and state.CTX.is_alive

    async def feed(chunk):
        await run_blocking_joined(write, chunk, sanity=alive)

    try:
        yield feed
    except BaseException:
        member.__exit__(*sys.exc_info())
        raise
    else:
        await run_blocking_joined(member.__exit__, None, None, None, sanity=alive)


async def _member(writer, path, name, output, target, compress):
    info = await _act('fs.file.info_async', path)
    if not info.is_file:
        raise OSError(f'{path}: ожидался обычный файл')
    stream = await _act('fs.binary.stream_read.begin', path, WINDOW)
    written = read = 0

    async def copy(write, threaded):
        nonlocal read, written
        while (chunk := await _act('fs.binary.stream_read.next', stream)) is not None:
            if threaded:
                await write(chunk)
            else:
                write(chunk)
            read += len(chunk)
            written += await _flush(output, target)

    try:
        member = writer.stream(name, size=info.size)
        if compress and info.size >= DEFLATE_POOL_THRESHOLD:
            async with _compressed_member(member) as write:
                await copy(write, True)
        else:
            with member as write:
                await copy(write, False)
        if read != info.size:
            raise OSError(f'{path}: размер файла изменился при упаковке')
        return written + await _flush(output, target)
    finally:
        await _act('fs.binary.stream_read.finish', stream)


async def archives_write_zip_async(members, target, compress):
    """Собрать ZIP из пар (путь обычного файла, имя в ZIP), вернуть размер. Вызывающий владеет временным путём."""
    output = Output()
    writer = archivelib.create(output, method='deflate' if compress else 'store')
    stream = await _act('fs.binary.stream_write.begin', target, False)
    written = 0
    try:
        for path, name in members:
            written += await _member(writer, path, name, output, stream, compress)
        writer.close()
        return written + await _flush(output, stream)
    except archivelib.ArchiveError as error:
        raise OSError(f'не удалось собрать ZIP: {error}') from error
    finally:
        await _act('fs.binary.stream_write.finish', stream)
