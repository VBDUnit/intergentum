# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись ZIP во временный файл модуля-вызывающего. Потоки файлов принадлежат актам ФС."""
from modules.archives import state
from modules.archives.lib import archivelib

FUNCTION = 'archives_write_zip_async'
WINDOW = 1 << 20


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


async def _member(writer, path, name, output, target):
    info = await _act('fs.file.info_async', path)
    if not info.is_file:
        raise OSError(f'{path}: ожидался обычный файл')
    stream = await _act('fs.binary.stream_read.begin', path, WINDOW)
    written = read = 0
    try:
        with writer.stream(name, size=info.size) as write:
            while (chunk := await _act('fs.binary.stream_read.next', stream)) is not None:
                write(chunk)
                read += len(chunk)
                written += await _flush(output, target)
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
            written += await _member(writer, path, name, output, stream)
        writer.close()
        return written + await _flush(output, stream)
    except archivelib.ArchiveError as error:
        raise OSError(f'не удалось собрать ZIP: {error}') from error
    finally:
        await _act('fs.binary.stream_write.finish', stream)
