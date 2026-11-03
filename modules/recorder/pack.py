# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Упаковка записи в один непрерывный архив `<запись>.tar.xz` (решение владельца 02.11).

Кадры соседних моментов почти одинаковы, а zip жмёт каждый файл отдельно: запись 22 МБ — 13 МБ в zip и 0,4 МБ в
tar.xz, где сначала все файлы склеиваются в поток, потом жмётся поток. Архив ложится рядом с папкой записи
(`recordings/<запись>.tar.xz`); внутри — папка записи целиком (кадры, `bodies/`, описание папки и значок): распаковал в
`recordings` — рекордер видит запись; рядом — `reader/`: читалка записи без системы (решение владельца 03.11).
Распаковка без системы — `tar -xf` (Windows 10+, Linux, macOS) или 7-Zip.

Модуль архивов не нужен: заголовки tar (`tarfile.TarInfo`) и сжатие xz (`lzma.LZMACompressor`) — чистые вычисления
stdlib, файлы читаются и пишутся актами ядра. Сжатие идёт порциями — кадр за кадром с ожиданием акта между ними: цикл
событий не держится долго, запись в память целиком не поднимается. Пишется во временное имя, в конце — переименование;
отказ — временный файл удаляется, оповещение. Идущая запись не пакуется (сначала стоп)."""
import lzma
import os
import tarfile

from modules.recorder import model, state, storage

SUFFIX = '.tar.xz'
TEMP = '.part'
BLOCK = tarfile.BLOCKSIZE
#: Доля прогресса, после которой модель вкладки обновляется (каждый шаг — запись меты модели в кадр).
PROGRESS_STEP = 5

LIST_ACT = 'fs.dir.list_async'
WRITE_BEGIN = 'fs.binary.stream_write.begin'
WRITE_NEXT = 'fs.binary.stream_write.next'
WRITE_FINISH = 'fs.binary.stream_write.finish'
#: Порция чтения файла записи (тело бинарного чанка бывает большим).
READ_PORTION = 4 * 1024 * 1024


#: Читалка записи в архиве (решение владельца 03.11): папка `reader/` рядом с папкой записи — скрипты и инструкции
#: набора `external_environment/trace_kit/` и копия базового слоя сериализации 078 той же сборки (`serialization078/`,
#: импорты переименованы) — запись читается без системы, версия читалки совпадает с версией формата.
READER = 'reader'
KIT_FOLDER = os.path.join(os.path.dirname(__file__), 'external_environment', 'trace_kit')
KIT_FILES = ('README.md', 'README.en.md', 'frames.py', 'labels.py', 'world.py', 'feed.py', 'stats.py')
SERIALIZATION_PACKAGE = 'serialization078'
SERIALIZATION_FILES = ('__init__.py', 'format.py', 'errors.py', 'record.py', 'reader.py', 'writer.py')
KERNEL_IMPORT = b'kernel.serialization'


def _serialization_folder():
    from kernel import serialization
    return os.path.dirname(serialization.__file__)


async def _reader_members():
    """Файлы читалки → `[(имя в архиве, байты)]`: набор модуля и копия читалки 078 ядра этой сборки."""
    out = []
    for name in KIT_FILES:
        out.append((f'{READER}/{name}', await storage.run_act(storage.READ_ACT, os.path.join(KIT_FOLDER, name))))
    folder = _serialization_folder()
    for name in SERIALIZATION_FILES:
        data = await storage.run_act(storage.READ_ACT, os.path.join(folder, name))
        out.append((f'{READER}/{SERIALIZATION_PACKAGE}/{name}',
                    bytes(data).replace(KERNEL_IMPORT, SERIALIZATION_PACKAGE.encode('ascii'))))
    return out


class PackError(ValueError):
    """Отказ упаковки по вине вызвавшего — текст вкладке."""


def archive_path(index):
    return index.path.rstrip('/\\') + SUFFIX


async def _members(index):
    """Файлы записи → `[(путь, имя в архиве, размер, mtime)]`: файлы корня записи, затем `bodies/`; временные — мимо."""
    out = []
    for folder, prefix in ((index.path, index.name), (os.path.join(index.path, storage.BODIES),
                                                      f'{index.name}/{storage.BODIES}')):
        if folder != index.path and not await storage.run_act(storage.EXISTS_ACT, folder):
            continue
        for entry in sorted(await storage.run_act(LIST_ACT, folder, True), key=lambda item: item.name):
            if not entry.is_file or entry.name.endswith((storage.TEMP_SUFFIX, TEMP)):
                continue
            modified = entry.modified.timestamp() if entry.modified is not None else 0
            out.append((os.path.join(folder, entry.name), f'{prefix}/{entry.name}', entry.size or 0, int(modified)))
    return out


def _header(name, size, mtime, kind=tarfile.REGTYPE):
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.type, info.mode = size, mtime, kind, 0o755 if kind == tarfile.DIRTYPE else 0o644
    return info.tobuf(format=tarfile.PAX_FORMAT)


class _Writer:
    """Поток tar → xz → файл кусками актов."""

    def __init__(self, talon, preset):
        self.talon = talon
        self.compressor = lzma.LZMACompressor(preset=preset)
        self.written = 0

    async def put(self, data):
        out = self.compressor.compress(data)
        if out:
            await storage.run_act(WRITE_NEXT, self.talon, out)
            self.written += len(out)

    async def close(self):
        out = self.compressor.flush()
        if out:
            await storage.run_act(WRITE_NEXT, self.talon, out)
            self.written += len(out)


async def _copy(writer, path, size):
    offset = 0
    while offset < size:
        data = await storage.run_act(storage.READ_ACT, path, offset, min(READ_PORTION, size - offset))
        if not data:
            raise OSError(f'файл {path} короче, чем был в перечне')
        await writer.put(data)
        offset += len(data)
    if size % BLOCK:
        await writer.put(b'\0' * (BLOCK - size % BLOCK))


def publish(name, value):
    """Модель вкладки: `packing` — запись → проценты; `None` — упаковка кончилась."""
    current = dict(model.get(model.PACKING) or {})
    if value is None:
        current.pop(name, None)
    else:
        current[name] = value
    model.set_values(**{model.PACKING: current})


async def _put_reader(writer, mtime):
    await writer.put(_header(READER, 0, mtime, tarfile.DIRTYPE))
    await writer.put(_header(f'{READER}/{SERIALIZATION_PACKAGE}', 0, mtime, tarfile.DIRTYPE))
    for name, data in await _reader_members():
        await writer.put(_header(name, len(data), mtime))
        await writer.put(bytes(data))
        if len(data) % BLOCK:
            await writer.put(b'\0' * (BLOCK - len(data) % BLOCK))


async def pack(index):
    """Упаковать запись → `{path, size, files}`; `OSError` — отказ диска (временный файл удалён)."""
    members = await _members(index)
    total = sum(size for _, _, size, _ in members) or 1
    target = archive_path(index)
    temporary = target + TEMP
    talon = await storage.run_act(WRITE_BEGIN, temporary, True)
    writer = _Writer(talon, state.SETTINGS.pack.preset)
    done, shown = 0, 0
    try:
        newest = max((mtime for *_, mtime in members), default=0)
        await writer.put(_header(index.name, 0, newest, tarfile.DIRTYPE))
        if any(member[1].startswith(f'{index.name}/{storage.BODIES}/') for member in members):
            await writer.put(_header(f'{index.name}/{storage.BODIES}', 0, newest, tarfile.DIRTYPE))
        for path, name, size, mtime in members:
            await writer.put(_header(name, size, mtime))
            await _copy(writer, path, size)
            done += size
            percent = done * 100 // total
            if percent >= shown + PROGRESS_STEP:
                shown = percent
                publish(index.name, percent)
        await _put_reader(writer, newest)
        await writer.put(b'\0' * (2 * BLOCK))
        await writer.close()
    except BaseException:
        await storage.run_act(WRITE_FINISH, talon)
        if await storage.run_act(storage.EXISTS_ACT, temporary):
            await storage.run_act(storage.DELETE_FILE_ACT, temporary)
        raise
    await storage.run_act(WRITE_FINISH, talon)
    if await storage.run_act(storage.EXISTS_ACT, target):
        await storage.run_act(storage.DELETE_FILE_ACT, target)
    await storage.run_act(storage.RENAME_ACT, temporary, target)
    return {'path': target, 'size': writer.written, 'files': len(members)}


ARCHIVE_TYPE = 'application/x-xz'


async def archive_size(index):
    """Размер готового архива записи (байт) или `None` — архива нет."""
    path = archive_path(index)
    folder, name = os.path.split(path)
    for entry in await storage.run_act(LIST_ACT, folder, True):
        if entry.is_file and entry.name == name:
            return entry.size or 0
    return None


async def read_archive(index, offset, size):
    """Окно байт архива записи: с `offset` не больше `size`; за концом — пусто."""
    total = await archive_size(index)
    if total is None:
        raise FileNotFoundError(f'архива записи {index.name} нет — сначала упакуйте её')
    if offset >= total or size <= 0:
        return b''
    return await storage.run_act(storage.READ_ACT, archive_path(index), offset, min(size, total - offset))


async def packed(index):
    """Есть ли архив записи рядом с её папкой."""
    return await storage.run_act(storage.EXISTS_ACT, archive_path(index))
