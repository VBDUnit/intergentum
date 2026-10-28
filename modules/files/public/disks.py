# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции виртуальных дисков (арх §8 `vdisk_*_pf`) — дисковые операции для кода модулей. Сигнатуры
Value-совместимые: имена, объёмы, пути — текстом и числами; хозяин приватного диска — идентификатор активности текстом
(не задан — действующее лицо вызова); образ — путь либо бинарный чанк. Исключения пролетают (тексты — по-английски).

Квоты, видимость, держатели, формат образа по расширению, правило шифрования образа — те же, что у тулов
(`vdisks`, `vdisk_images`): тулы и публичные функции — две двери к одной механике.

Синхронные формы — `BlockingIOError`, когда нужна асинхронная работа (как у записи холодного чанка,
`public/binary.py`): снос с сохранением при удалении (дамп — асинхронный акт) и любые операции с глобальными дисками —
их создаёт, меняет и сносит головной процесс по запросу (решение владельца 23.10, `vdisk_shared`). Глобальный диск из
образа не поднимается: создать глобальный и скопировать внутрь.

**Копирование** между настоящей файловой системой и диском — композиция обычных файловых актов (решение владельца
23.10: отдельных актов `vdisk.fs.copy_in` / `copy_out` нет — маршрутизатор и так ведёт любой путь, со всеми гейтами
и защитами ядра). Папка копируется деревом. Прогресс — `progress(сделано_байт, всего_байт)` после каждого файла."""
import errno

from kernel.acts import names as act_names
from kernel.entities.identifiers import Identifier
from modules.files import state, vdisk_images, vdisk_shared, vdisks
from modules.files.public.binary import _async, _chunk_of, canonical, write_stream


def _owner(sort, owner):
    if sort != vdisks.PRIVATE:
        return None
    if owner is None:
        found = vdisks.caller()
        if found is None:
            raise ValueError('a private disk needs an owner: pass owner (an activity id) or call from an activity')
        return found
    return Identifier.parse(owner) if isinstance(owner, str) else owner


def _summary(volume, shaded=False):
    return {'name': volume.name, 'mount': volume.mount, 'sort': volume.sort, 'size': volume.size,
            'shading': shaded}


def _visible(name):
    volume = vdisks.by_name(name)
    if volume is None or not vdisks.visible_to(volume, vdisks.caller()):
        raise FileNotFoundError(errno.ENOENT, 'No such virtual disk', name)
    return volume


def vdisk_create_pf(name, size, sort=vdisks.PRIVATE, owner=None, cluster=None, encryption=None,
                    children_visible=False, visible=True, shading=False, save_policy='none', dump_path=None,
                    in_snapshot='no'):
    """Создать приватный диск → сводка `{name, mount, sort, size, shading}` (`shading` — затенил ли настоящий
    носитель); глобальный — `BlockingIOError` (асинхронная форма)."""
    if sort == vdisks.GLOBAL:
        raise BlockingIOError(errno.EAGAIN, 'global disks are created by the head process — use vdisk_create_pf_async',
                              name)
    volume, shaded = vdisks.create(
        name, vdisks.parse_size(size), sort=sort, owner=_owner(sort, owner), cluster=cluster, encryption=encryption,
        children_visible=children_visible, visible=visible, shading=shading, save_policy=save_policy,
        dump_path=canonical(dump_path) if dump_path else None, in_snapshot=in_snapshot)
    return _summary(volume, shaded)


async def vdisk_create_pf_async(name, size, sort=vdisks.PRIVATE, owner=None, cluster=None, encryption=None,
                                children_visible=False, visible=True, shading=False, save_policy='none',
                                dump_path=None, in_snapshot='no'):
    """Создать диск → сводка; глобальный — у головного процесса, здесь — подключение."""
    if sort != vdisks.GLOBAL:
        return vdisk_create_pf(name, size, sort, owner, cluster, encryption, children_visible, visible, shading,
                               save_policy, dump_path, in_snapshot)
    volume = await vdisk_shared.create(name=name, size=vdisks.parse_size(size), cluster=cluster, encryption=encryption,
                                       visible=visible, shading=shading, save_policy=save_policy,
                                       dump_path=canonical(dump_path) if dump_path else None, in_snapshot=in_snapshot)
    if volume is None:
        raise OSError(errno.EIO, 'the global disk was created but could not be attached in this process', name)
    return _summary(volume, volume.shading)


def vdisk_delete_pf(name):
    """Снести видимый приватный диск без сохранения; с сохранением при удалении и глобальный — `BlockingIOError`
    (асинхронная форма)."""
    volume = _visible(name)
    if volume.sort == vdisks.GLOBAL:
        raise BlockingIOError(errno.EAGAIN, 'global disks are deleted by the head process — use vdisk_delete_pf_async',
                              name)
    if volume.save_policy == 'on_delete' and state.SETTINGS.vdisks.dump_on_delete:
        raise BlockingIOError(errno.EAGAIN, 'the disk is saved on delete — use vdisk_delete_pf_async', name)
    vdisks.delete(volume)
    return True


async def vdisk_delete_pf_async(name):
    """Снести видимый диск; при `save_policy=on_delete` — сначала сохранить (в пределах настроек и лимитов);
    глобальный сносит головной процесс."""
    volume = _visible(name)
    if volume.sort == vdisks.GLOBAL:
        await vdisk_shared.ask('delete', name=volume.name)
        vdisk_shared.detach(volume.mount, volume.library)
        return True
    await vdisk_images.delete_saving(volume)
    return True


async def vdisk_dump_pf(name, image_path=None, decrypt=False, compress=False, reencrypt_key=None, format=None):
    """Образ видимого диска: путь задан — в файл (формат по расширению или `format`) → путь; не задан — бинарный чанк
    образа (формат — `format` или дамп)."""
    volume = _visible(name)
    target = canonical(image_path) if image_path else None
    image_format = vdisk_images.format_of(target or '', format)
    vdisk_images.check_secrecy(volume, image_format, decrypt, reencrypt_key)
    data = await vdisk_images.dump(volume, image_format, compress=compress, key=reencrypt_key)
    if target is None:
        extension = 'vbdump' if image_format == 'vbdump' else 'img' if image_format.startswith('img') else 'vhd'
        stem = volume.mount.strip('/').rstrip(':').replace('/', '_') or 'disk'
        return _chunk_of(f'/{stem}.{extension}', data, None)
    await vdisk_images.write(target, data)
    return target


async def vdisk_load_pf(source, name, encryption_key=None, sort=vdisks.PRIVATE, owner=None, children_visible=False):
    """Поднять диск из образа: путь файла или бинарный чанк (формат — по содержимому) → имя диска."""
    if sort == vdisks.GLOBAL:
        raise ValueError('a global disk is not mounted from an image: create it (head process) and copy in')
    if isinstance(source, str):
        data = await vdisk_images.read(canonical(source))
    else:
        data = bytes(await source.read_all_async())
    volume = await vdisk_images.mount(data, name, sort=sort, owner=_owner(sort, owner), key=encryption_key,
                                      children_visible=children_visible)
    return volume.name


async def _copy(source, target, progress):
    """Файл или дерево `source` → `target` обычными файловыми актами → скопировано байт. Файл — окнами
    `[feed_io].window_bytes` (`write_stream`): большой файл в память целиком не поднимается."""
    found = await _async(act_names.FS_FILE_INFO_ACT_NAME, source)
    files = []

    async def collect(path, into):
        info = await _async(act_names.FS_FILE_INFO_ACT_NAME, path)
        if not info.is_dir:
            files.append((path, into, info.size))
            return
        await _async(act_names.FS_DIR_CREATE_ACT_NAME, into, True)
        for entry in await _async(act_names.FS_DIR_LIST_ACT_NAME, path):
            await collect(f'{path.rstrip("/")}/{entry.name}', f'{into.rstrip("/")}/{entry.name}')

    if found.is_dir:
        await collect(source, target)
    else:
        files.append((source, target, found.size))
    total = sum(size for _path, _into, size in files)
    done = 0
    for path, into, size in files:
        await write_stream(into, lambda offset, length, path=path: _async(act_names.FS_BINARY_READ_ACT_NAME, path,
                                                                        offset, length), size)
        done += size
        if progress is not None:
            progress(done, total)
    return done


def _on_disk(path):
    return vdisks.locate(path) is not None


async def vdisk_copy_in_pf(src, dst, progress=None):
    """С настоящего пути на видимый виртуальный диск (файл или папка деревом) → скопировано байт."""
    source, target = canonical(src), canonical(dst)
    if _on_disk(source) or not _on_disk(target):
        raise ValueError(f'copy_in copies from a real path to a virtual disk: {src!r} → {dst!r}')
    return await _copy(source, target, progress)


async def vdisk_copy_out_pf(src, dst, progress=None):
    """С видимого виртуального диска на настоящий путь (файл или папка деревом) → скопировано байт."""
    source, target = canonical(src), canonical(dst)
    if not _on_disk(source) or _on_disk(target):
        raise ValueError(f'copy_out copies from a virtual disk to a real path: {src!r} → {dst!r}')
    return await _copy(source, target, progress)


FUNCTIONS = (
    ('vdisk_create_pf', vdisk_create_pf, 'создать виртуальный диск (name, size, sort, owner, cluster, encryption, '
     'children_visible, visible, shading, save_policy, dump_path, in_snapshot) → сводка', False),
    ('vdisk_create_pf_async', vdisk_create_pf_async, 'создать виртуальный диск; глобальный — у головного процесса '
     '(те же аргументы) → сводка', True),
    ('vdisk_delete_pf', vdisk_delete_pf, 'снести видимый диск без сохранения (name); с сохранением при удалении — '
     'BlockingIOError', False),
    ('vdisk_delete_pf_async', vdisk_delete_pf_async, 'снести видимый диск, по save_policy — с сохранением (name)',
     True),
    ('vdisk_dump_pf', vdisk_dump_pf, 'образ диска в файл → путь, или бинарным чанком (name, image_path, decrypt, '
     'compress, reencrypt_key, format)', True),
    ('vdisk_load_pf', vdisk_load_pf, 'поднять диск из образа: путь или чанк (source, name, encryption_key, sort, '
     'owner, children_visible) → имя', True),
    ('vdisk_copy_in_pf', vdisk_copy_in_pf, 'настоящий путь → виртуальный диск, файл или дерево (src, dst, progress) '
     '→ байт', True),
    ('vdisk_copy_out_pf', vdisk_copy_out_pf, 'виртуальный диск → настоящий путь, файл или дерево (src, dst, progress) '
     '→ байт', True),
)
