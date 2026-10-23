# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов виртуальных дисков (арх files §10 `vdisk.*`, §12 «Тело акта»): тома — живые объекты либы `vbdisk` в
карантине модуля, ключ `vdisk:<имя тома в либе>`; работа с либой — только здесь (буфер тома через границу акта не
проходит). Тело видит аргументы, карантин и внешний мир — больше ничего: видимость, хозяин, квоты, теневая копия
параметров — у обёрток (`modules/files/vdisks.py`).

Файловые операции над томом (`volume_fs`) зовёт тело затеняющего `fs.*`-акта (`acts/shadow.py`), когда обёртка дала
адрес тома (`vdisk_address`). Ответы — как у актов ядра: `FileInfo`, `DirEntry`, `LinkInfo`, стандартные ошибки ОС
(`os_errors`); ошибки либы переводятся в них же: нет места — `ENOSPC`, квота либы — `EDQUOT`, замок тома не взят —
`EAGAIN`, том под подозрением после смерти писателя — `EIO` с отчётом. Дописывания у FAT нет — читаем, дописываем,
пишем (как у лентовых точек). Чтения диапазона у либы нет — файл читается целиком и режется (тома — в памяти)."""
import datetime
import errno
import stat

from kernel.acts.results import LINK_KIND_DIR, LINK_KIND_FILE, DirEntry, FileInfo, LinkInfo
from modules.files import feed, os_errors, vdisk_address
from modules.files.acts import vdisk_host
from modules.files.lib.vbdisk import DiskConfig, VirtualDisk
from modules.files.lib.vbdisk import dump as vbdisk_dump
from modules.files.lib.vbdisk import errors as vbdisk_errors
from sync.base import deadline_sanity
from sync.os_world import os_world
from sync.threads import run_blocking

KEY_PREFIX = 'vdisk:'
FILE_MODE = stat.S_IFREG | 0o666
DIR_MODE = stat.S_IFDIR | 0o777
#: Время без даты в записи FAT (корень, старые записи) — начало эпохи: «неизвестно», а не «сейчас».
EPOCH = 0.0


def key_of(volume):
    return KEY_PREFIX + volume


def disk_of(volume, quarantine, path):
    """Живой том из карантина; нет — честное «нет такого» (том снесли между проверкой обёртки и телом)."""
    found, disk = quarantine.try_get(key_of(volume))
    if not found:
        raise os_errors.not_found(path)
    return disk


def _local(timestamp):
    return datetime.datetime.fromtimestamp(EPOCH if timestamp is None else timestamp).astimezone()


def _translated(error, path):
    """Ошибка либы → ошибка ОС того же смысла (вызывающий видит обычную файловую систему)."""
    if isinstance(error, vbdisk_errors.DiskFullError):
        return OSError(errno.ENOSPC, f'No space left on the virtual disk ({error})', path)
    if isinstance(error, vbdisk_errors.QuotaError):
        return OSError(errno.EDQUOT, f'Virtual disk quota exceeded ({error})', path)
    if isinstance(error, vbdisk_errors.LockError):
        return OSError(errno.EAGAIN, f'The virtual disk is busy ({error})', path)
    if isinstance(error, vbdisk_errors.VolumeGone):
        return OSError(errno.ENOENT, 'The virtual disk was deleted by the process that created it', path)
    return OSError(errno.EIO, f'Virtual disk error ({type(error).__name__}: {error})', path)


def _arg(args, index, default):
    return args[index] if len(args) > index else default


def _check_data(data, path):
    if not isinstance(data, (bytes, bytearray)):
        raise os_errors.invalid(path)
    return bytes(data)


def _info(fs, inner):
    found = fs.stat(inner)
    is_dir = bool(found['is_dir'])
    return FileInfo(found['size'], _local(found['mtime']), _local(found['ctime']), is_dir, not is_dir,
                    DIR_MODE if is_dir else FILE_MODE)


def _read(fs, inner):
    return bytes(fs.read_file(inner))


def _write(fs, inner, data, overwrite):
    if not overwrite and fs.exists(inner):
        raise os_errors.exists(inner)
    fs.write_file(inner, data)
    return len(data)


def _delete_tree(fs, inner):
    for name in fs.listdir(inner):
        child = inner.rstrip('/') + '/' + name
        if fs.isdir(child):
            _delete_tree(fs, child)
        else:
            fs.remove(child)
    fs.rmdir(inner)


def _rename(fs, inner, other, path):
    target = vdisk_address.decode(other)
    if target is None:
        raise os_errors.cross_device(path, other)           # том ↔ реальный путь — разные носители
    _operation, volume, destination = target
    if fs.exists(destination) and not fs.isdir(destination):
        fs.remove(destination)                               # как `os.replace`: файл-цель заменяется
    fs.rename(inner, destination)
    return None


def _patch(fs, inner, offset, data):
    body = bytearray(_read(fs, inner))
    if offset > len(body):
        body.extend(bytes(offset - len(body)))
    body[offset:offset + len(data)] = data
    fs.write_file(inner, bytes(body))
    return len(data)


def _hash(fs, inner, algorithm):
    digest = feed.new_hash(algorithm, inner)
    digest.update(_read(fs, inner))
    return digest.hexdigest()


def _operate(fs, operation, inner, args, path):
    if operation == 'read':
        return _read(fs, inner)
    if operation == 'write':
        return _write(fs, inner, _check_data(_arg(args, 1, b''), path), bool(_arg(args, 2, True)))
    if operation == 'append':
        data = _check_data(_arg(args, 1, b''), path)
        before = _read(fs, inner) if fs.exists(inner) else b''
        fs.write_file(inner, before + data)
        return len(data)
    if operation == 'info':
        return _info(fs, inner)
    if operation == 'link_info':
        if not fs.exists(inner):
            return None
        return LinkInfo(LINK_KIND_DIR if fs.isdir(inner) else LINK_KIND_FILE, 1)
    if operation == 'exists':
        return fs.exists(inner)
    if operation == 'delete':
        if fs.isdir(inner):
            raise os_errors.is_dir(path)
        fs.remove(inner)
        return None
    if operation == 'rename':
        return _rename(fs, inner, _arg(args, 1, None), path)
    if operation == 'dir_list':
        out = []
        for name in fs.listdir(inner):
            found = fs.stat(inner.rstrip('/') + '/' + name)
            is_dir = bool(found['is_dir'])
            out.append(DirEntry(found['name'] or name, is_dir, not is_dir, 0 if is_dir else found['size']))
        return out
    if operation == 'dir_create':
        if bool(_arg(args, 1, True)):
            fs.makedirs(inner)
        else:
            fs.mkdir(inner)
        return None
    if operation == 'dir_delete':
        if bool(_arg(args, 1, False)):
            _delete_tree(fs, inner)
        else:
            fs.rmdir(inner)
        return None
    if operation == 'binary_read':
        offset = _arg(args, 1, 0)
        length = _arg(args, 2, None)
        body = _read(fs, inner)
        return body[offset:] if length is None else body[offset:offset + length]
    if operation == 'binary_probe':
        return _read(fs, inner)[:_arg(args, 1, 512)]
    if operation == 'binary_patch':
        return _patch(fs, inner, _arg(args, 1, 0), _check_data(_arg(args, 2, b''), path))
    if operation == 'binary_hash':
        return _hash(fs, inner, _arg(args, 1, 'sha256'))
    if operation == 'binary_scan':
        return feed.scan(_read(fs, inner), _check_data(_arg(args, 1, b''), path), _arg(args, 2, 1),
                         bool(_arg(args, 3, True)), _arg(args, 4, None), _arg(args, 5, None))
    if operation == 'binary_filled':
        body = _read(fs, inner)
        return body.count(_arg(args, 1, 0)) == len(body)
    raise os_errors.not_supported(path)


def volume_fs(address, args, quarantine):
    """Файловая операция над томом по адресу обёртки (`args` — аргументы акта ядра; путь — первый)."""
    vdisk_host.install()
    operation, volume, inner = vdisk_address.decode(address)
    path = inner
    fs = disk_of(volume, quarantine, path).fs
    try:
        return _operate(fs, operation, inner, args, path)
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, path) from None
    except OSError as error:
        raise _standard(error, path) from None


def _standard(error, path):
    """Голое исключение файлового API либы (без errno и имени) → ошибка ОС того же смысла с путём."""
    if error.errno is not None:
        return error
    if isinstance(error, FileNotFoundError):
        return os_errors.not_found(path)
    if isinstance(error, IsADirectoryError):
        return os_errors.is_dir(path)
    if isinstance(error, NotADirectoryError):
        return os_errors.not_dir(path)
    if isinstance(error, FileExistsError):
        return os_errors.exists(path)
    if 'not empty' in str(error):
        return os_errors.error(errno.ENOTEMPTY, path)
    return OSError(errno.EIO, str(error), path)


# --- тома: создание, снос, перечень (акты `vdisk.volume.*`) ---

def _summary(volume, disk):
    """Сводка тома простыми данными (через границу акта едут только они)."""
    info = disk.info()
    return {'volume': volume, 'size': info['volume_size'], 'used': disk.current_footprint(),
            'cluster': info['cluster_size'] or 0, 'cipher': info['cipher'], 'suspect': info['suspect'].get('state')
            if isinstance(info['suspect'], dict) else None}


def volume_create(volume, size, cluster, encryption, label, *, quarantine):
    """Сегмент разделяемой памяти + FAT32 (тело `vdisk.volume.create`). Имя тома в либе даёт обёртка; занято в
    карантине или в машине — `FileExistsError`."""
    vdisk_host.install()
    if quarantine.contains(key_of(volume)):
        raise os_errors.exists(volume)
    try:
        disk = VirtualDisk.create(DiskConfig(size_bytes=size, name=volume, cluster_size=cluster,
                                             encryption=encryption, label=label))
        disk.format_fs(cluster_size=cluster, label=label)
    except FileExistsError:
        raise os_errors.exists(volume) from None
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None
    if not quarantine.try_add(key_of(volume), disk):        # гонка двух создателей одного имени в процессе
        disk.destroy()
        raise os_errors.exists(volume)
    return _summary(volume, disk)


def volume_delete(volume, *, quarantine):
    """Снести том и освободить сегмент (тело `vdisk.volume.delete`); тома нет — «нет такого». Том чужого процесса
    (подключение) — только отцепиться: снести диск может лишь процесс-создатель (решение владельца 23.10)."""
    found, disk = quarantine.try_remove(key_of(volume))
    if not found:
        raise os_errors.not_found(volume)
    if disk.is_server:
        disk.destroy()
    else:
        disk.close()
    return None


def volume_list(*, quarantine):
    """Перечень живых томов процесса из карантина (тело `vdisk.volume.list`): актуально, не из теневой копии."""
    out = []
    for key, disk in quarantine.snapshot():
        if isinstance(key, str) and key.startswith(KEY_PREFIX):
            out.append(_summary(key[len(KEY_PREFIX):], disk))
    return out


# --- образы томов: дамп и подъём (акты `vdisk.volume.dump` / `vdisk.volume.load`) ---

#: Форматы образа: свой дамп либы (сжатие, шифрование ключом, проверка целостности) и образы диска — голый том,
#: том с MBR, VHD (Windows монтирует сам). Выбор — по расширению пути или явно (решение владельца 23.10).
FORMAT_DUMP = 'vbdump'
FORMATS = (FORMAT_DUMP, 'img', 'img-mbr', 'vhd')
#: Потолок одного дампа или подъёма, секунды (том до 2 ТБ — часы; живые диски — сотни МБ).
IMAGE_DEADLINE = 3600.0


def _dump(volume, image_format, compress, key, quarantine):
    """Образ тома байтами (тело `vdisk.volume.dump`). Образ диска (img, img-mbr, vhd) — всегда открытый: его читает
    чужой софт; дамп — открытый без ключа, с ключом — зашифрован им (пароль). Решает, можно ли так, обёртка."""
    disk = disk_of(volume, quarantine, volume)
    try:
        if image_format == FORMAT_DUMP:
            return disk.save_dump(password=key, compress=bool(compress)) if key else \
                disk.save_dump(compress=bool(compress))
        return bytes(disk.export_image(fmt=image_format, decrypt=True))
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None


def _load(data, volume, encryption, key, quarantine):
    """Новый том из байтов образа (тело `vdisk.volume.load`): дамп либы узнаётся по сигнатуре (ключ — если дамп
    зашифрован), иначе образ диска (img, img-mbr, vhd — либа узнаёт сама). Вход недоверенный: структуру либа
    обходит под бюджетом до того, как том станет живым."""
    vdisk_host.install()
    if quarantine.contains(key_of(volume)):
        raise os_errors.exists(volume)
    try:
        if bytes(data[:len(vbdisk_dump.DUMP_MAGIC)]) == vbdisk_dump.DUMP_MAGIC:
            data = vbdisk_dump.load_dump(bytes(data), password=key) if key else vbdisk_dump.load_dump(bytes(data))
        disk = VirtualDisk.import_image(data, mlock=False, encryption=encryption, name=volume)
    except FileExistsError:
        raise os_errors.exists(volume) from None
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None
    except ValueError as error:                         # не образ FAT32: заголовок, геометрия
        raise OSError(errno.EINVAL, f'Not a disk image or dump ({error})', volume) from None
    if not quarantine.try_add(key_of(volume), disk):
        disk.destroy()
        raise os_errors.exists(volume)
    return _summary(volume, disk)


async def volume_dump(volume, image_format, compress, key, *, quarantine):
    """Тело `vdisk.volume.dump` (асинхронный акт, арх §10): либа — в пуле потоков, цикл событий не ждёт."""
    return await run_blocking(_dump, volume, image_format, compress, key, quarantine,
                              sanity=deadline_sanity(IMAGE_DEADLINE, os_world().monotonic))


async def volume_load(data, volume, encryption, key, *, quarantine):
    """Тело `vdisk.volume.load` (асинхронный акт, арх §10): либа — в пуле потоков."""
    return await run_blocking(_load, data, volume, encryption, key, quarantine,
                              sanity=deadline_sanity(IMAGE_DEADLINE, os_world().monotonic))


# --- кадры тома для снимков мира (акты `vdisk.volume.capture` / `vdisk.volume.restore`) ---
#
# ВРЕМЕННОЕ РЕШЕНИЕ ДО РЕФОРМЫ ЯДРА ПО ОБЯЗАТЕЛЬНЫМ ФУНКЦИЯМ МОДУЛЯ (решение владельца 23.10): кадр тома снимается под
# замком ядра (функции состояния модуля), поэтому только у томов не больше `vdisks.SNAPSHOT_LIMIT` и без сжатия —
# сырой снимок тома либы (метаданные и шифротекст, копия памяти) и ключ, без которого его не поднять.

def volume_capture(volume, known_generation, *, quarantine):
    """Тело атомарного акта `vdisk.volume.capture`: поколение тома и — если оно не равно `known_generation` — сырой
    снимок тома и его ключ; тома нет — `None`."""
    found, disk = quarantine.try_get(key_of(volume))
    if not found:
        return None
    generation = disk.generation()
    if generation == known_generation:
        return {'generation': generation}
    try:
        return {'generation': generation, 'image': disk.snapshot(),
                'key': disk.export_key() if disk.encrypted else None}
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None


def _restore(image, volume, key, quarantine):
    vdisk_host.install()
    if quarantine.contains(key_of(volume)):
        raise os_errors.exists(volume)
    try:
        disk = VirtualDisk.restore_from_snapshot(image, key=key, mlock=False, name=volume)
    except FileExistsError:
        raise os_errors.exists(volume) from None
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None
    if not quarantine.try_add(key_of(volume), disk):
        disk.destroy()
        raise os_errors.exists(volume)
    return _summary(volume, disk)


async def volume_restore(image, volume, key, *, quarantine):
    """Тело `vdisk.volume.restore` (асинхронный акт): том из сырого снимка либы — в пуле потоков."""
    return await run_blocking(_restore, image, volume, key, quarantine,
                              sanity=deadline_sanity(IMAGE_DEADLINE, os_world().monotonic))



# --- диски между процессами (акты `vdisk.volume.share` / `vdisk.volume.attach`) ---
#
# Хозяин диска — процесс, который его создал: он отдаёт ручку либы (имя сегмента, размеры, идентификатор экземпляра —
# простые данные) и ключ; другие процессы подключаются, читают и пишут, но снести диск не могут.

def volume_share(volume, *, quarantine):
    """Тело `vdisk.volume.share`: ручка тома и ключ для подключения другого процесса; тома нет — `None`."""
    found, disk = quarantine.try_get(key_of(volume))
    if not found:
        return None
    return {'handle': disk.handle.to_dict(), 'key': disk.export_key() if disk.encrypted else None}


def volume_attach(volume, handle, key, *, quarantine):
    """Тело `vdisk.volume.attach`: подключиться к тому другого процесса по ручке и ключу (тот же сегмент памяти)."""
    vdisk_host.install()
    if quarantine.contains(key_of(volume)):
        raise os_errors.exists(volume)
    try:
        disk = VirtualDisk.attach(handle, key=key)
    except vbdisk_errors.VBDiskError as error:
        raise _translated(error, volume) from None
    if not quarantine.try_add(key_of(volume), disk):
        disk.close()
        raise os_errors.exists(volume)
    return _summary(volume, disk)
