# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы виртуальных дисков (арх §7, группы `vdisk` и `vdisk_global`): создать, затенить настоящее имя, удалить,
изменить, перечень, сведения, сохранить образ в файл, поднять диск из образа. Диск — FAT32 в оперативной памяти; файлы на нём читают и пишут все файловые тулы и любой
код системы обычными путями (`Ъ:\\отчёт.txt`, `/vol1/data.csv`).

Хозяин приватного диска — агент, вызвавший тул (тул действует от его имени, `vdisks.acting`): его тулы видят диск;
с `children_visible` — ещё и его потомки; эмиттер — никогда. Глобальный диск видят все; его тулы — только по прямому
сильному разрешению (`only_direct_resolution`, арх §15). Чужой приватный диск для вызывающего не существует — ответ
«диска нет», не «чужой» (факт существования не раскрывается). Приватный диск живёт, пока жив хозяин или (с
`children_visible`) кто-то из его потомков (`vdisks.track`).

Снапшот-контракты (арх §16): создать и удалить — РЕСТАРТ СО СВЕРКОЙ по собственным сущностям (диск с именем есть и
хозяин — я → успех; диска нет → «удалён»), изменить, перечень, сведения — РЕСТАРТ; сохранить образ — передамп (образ текущего состояния — валидный образ);
поднять из образа — сверка по имени тома."""
from modules.files import state, texts, vdisk_images, vdisk_shared, vdisks
from modules.files.tools import paths as pathing
from modules.files.tools.common import (GROUP_VDISK, GROUP_VDISK_GLOBAL, RESTART, RESTARTED, argument, as_bool,
                                        as_choice, as_int, context_argument, joined, refuse, tool)

#: Что можно менять у диска (арх §7 `modify_*`): видимость в списке, видимость потомкам, политика сохранения,
#: содержимое в снимках мира.
MODIFIABLE = ('visible', 'children_visible', 'save_policy', 'in_snapshot')


def _owner():
    current = vdisks.feed._current_activity()
    return vdisks.acting(current)


def _size(value):
    try:
        return vdisks.parse_size(value)
    except ValueError:
        raise refuse('vdisk_size', value=value) from None


def _visible_names(owner):
    return ', '.join(volume.name for volume in vdisks.visible_volumes(owner)) or '—'


def _find(name, owner):
    """Свой видимый диск по имени; невидимый или нет — «диска нет» со списком видимых."""
    volume = vdisks.by_name(name)
    if volume is None or not vdisks.visible_to(volume, owner):
        raise refuse('vdisk_not_found', name=name, names=_visible_names(owner))
    return volume


def _sort_text(volume):
    return texts.text('vdisk_private' if volume.sort == vdisks.PRIVATE else 'vdisk_global')


async def _create(name, size, sort, owner, cluster, encryption, children_visible, visible, save_policy, shading,
                  dump_path=None, in_snapshot=None):
    if RESTARTED.get():
        existing = vdisks.by_name(name)
        if existing is not None and existing.sort == sort and existing.owner == owner:
            return texts.text('vdisk_created', name=existing.name, size=vdisks.human_size(existing.size),
                              cluster=existing.cluster, encryption=existing.encryption, shading='')
    try:
        fields = dict(
            cluster=as_int('cluster', cluster, low=512, high=65536) if cluster is not None else None,
            encryption=as_choice('encryption', encryption, tuple(vdisks.CIPHERS)) if encryption is not None else None,
            visible=as_bool('visible', visible) if visible is not None else True,
            save_policy=as_choice('save_policy', save_policy, vdisks.SAVE_POLICIES) if save_policy is not None
            else 'none', shading=shading,
            dump_path=(await pathing.locate_async(dump_path, pathing.NEW, 'dump_path')).path if dump_path else None,
            in_snapshot=as_choice('in_snapshot', in_snapshot, vdisks.IN_SNAPSHOT) if in_snapshot is not None
            else 'no')
        if sort == vdisks.GLOBAL:                       # глобальные создаёт головной процесс; здесь — подключение
            volume = await vdisk_shared.create(name=name, size=_size(size), **fields)
            if volume is None:
                raise refuse('vdisk_exists', name=name, reason='the disk was created but could not be attached here')
            real = volume.shading
        else:
            volume, real = vdisks.create(
                name, _size(size), sort=sort, owner=owner,
                children_visible=as_bool('children_visible', children_visible) if children_visible is not None
                else False, **fields)
    except vdisks.DumpRefused as error:
        raise refuse('vdisk_image', reason=str(error)) from None
    except vdisks.DiskNameError as error:
        raise refuse('vdisk_name', name=name, reason=str(error)) from None
    except FileExistsError as error:
        raise refuse('vdisk_exists', name=name, reason=str(error)) from None
    except vdisks.QuotaExceeded as error:
        raise refuse('vdisk_quota', reason=str(error)) from None
    note = texts.text('vdisk_shading', name=volume.name) if real else ''
    return texts.text('vdisk_created', name=volume.name, size=vdisks.human_size(volume.size), cluster=volume.cluster,
                      encryption=volume.encryption, shading=note)


async def create_virtual_disk(name, size, children_visible, cluster=None, encryption=None, visible=None,
                              save_policy=None, dump_path=None, in_snapshot=None):
    return await _create(name, size, vdisks.PRIVATE, _owner(), cluster, encryption, children_visible, visible,
                         save_policy, False, dump_path, in_snapshot)


async def create_shading_virtual_disk(name, size, children_visible, cluster=None, encryption=None, visible=None,
                                      save_policy=None, dump_path=None, in_snapshot=None):
    return await _create(name, size, vdisks.PRIVATE, _owner(), cluster, encryption, children_visible, visible,
                         save_policy, True, dump_path, in_snapshot)


async def create_global_disk(name, size, cluster=None, encryption=None, visible=None, save_policy=None,
                             dump_path=None, in_snapshot=None):
    return await _create(name, size, vdisks.GLOBAL, None, cluster, encryption, None, visible, save_policy, False,
                         dump_path, in_snapshot)


async def create_shading_global_disk(name, size, cluster=None, encryption=None, visible=None, save_policy=None,
                                     dump_path=None, in_snapshot=None):
    return await _create(name, size, vdisks.GLOBAL, None, cluster, encryption, None, visible, save_policy, True,
                         dump_path, in_snapshot)


def _own(name, sort, owner, other_tool):
    """Диск для изменения или удаления: видимый, нужного сорта, у приватного — хозяин вызывающий."""
    volume = _find(name, owner)
    if volume.sort != sort:
        raise refuse('vdisk_wrong_sort', name=volume.name, sort=_sort_text(volume), tool=other_tool)
    if sort == vdisks.PRIVATE and volume.owner != owner:
        raise refuse('vdisk_not_owner', name=volume.name)
    return volume


async def _delete(name, sort, other_tool):
    owner = _owner()
    if RESTARTED.get() and vdisks.by_name(name) is None:
        return texts.text('vdisk_deleted', name=name)             # повтор после сноса: цель достигнута
    volume = _own(name, sort, owner, other_tool)
    if sort == vdisks.GLOBAL:                           # глобальный сносит головной процесс; здесь — отцепиться
        await vdisk_shared.ask('delete', name=volume.name)
        vdisk_shared.detach(volume.mount, volume.library)
    else:
        await vdisk_images.delete_saving(volume)
    return texts.text('vdisk_deleted', name=volume.name)


async def delete_virtual_disk(name):
    return await _delete(name, vdisks.PRIVATE, 'delete_global_disk')


async def delete_global_disk(name):
    return await _delete(name, vdisks.GLOBAL, 'delete_virtual_disk')


def _params(value):
    changes = {}
    for piece in str(value).replace(';', ',').split(','):
        if not piece.strip():
            continue
        key, separator, raw = piece.partition('=')
        key = key.strip().casefold()
        if not separator or key not in MODIFIABLE:
            raise refuse('vdisk_params', value=value, keys=', '.join(MODIFIABLE))
        if key == 'save_policy':
            changes[key] = as_choice(key, raw.strip(), vdisks.SAVE_POLICIES)
        elif key == 'in_snapshot':
            changes[key] = as_choice(key, raw.strip(), vdisks.IN_SNAPSHOT)
        else:
            changes[key] = as_bool(key, raw.strip())
    if not changes:
        raise refuse('vdisk_params', value=value, keys=', '.join(MODIFIABLE))
    return changes


async def _modify(name, params, sort, other_tool):
    owner = _owner()
    volume = _own(name, sort, owner, other_tool)
    changes = _params(params)
    if sort == vdisks.GLOBAL:                           # параметры глобального меняет головной процесс
        await vdisk_shared.ask('modify', name=volume.name, changes=changes)
        vdisk_shared.apply_modified(volume.mount, volume.library, changes)
    else:
        vdisks.modify(volume, changes)
    return texts.text('vdisk_modified', name=volume.name,
                      changes=', '.join(f'{key}={value}' for key, value in changes.items()))


async def modify_virtual_disk(name, params):
    return await _modify(name, params, vdisks.PRIVATE, 'modify_global_disk')


async def modify_global_disk(name, params):
    return await _modify(name, params, vdisks.GLOBAL, 'modify_virtual_disk')


def _flags(volume, summary):
    flags = ''
    if not volume.visible:
        flags += texts.text('vdisk_flag_hidden')
    if volume.shading:
        flags += texts.text('vdisk_flag_shading')
    if summary.get('suspect') not in (None, 'clean', 'ok', ''):
        flags += texts.text('vdisk_flag_suspect', state=summary.get('suspect'))
    return flags


async def list_virtual_disks(context=None):
    owner = _owner()
    lines = []
    for volume, summary in vdisks.summaries():
        own_private = volume.sort == vdisks.PRIVATE and volume.owner == owner
        if not volume.visible and not own_private:
            continue
        lines.append(texts.text('vdisk_line', name=volume.name, sort=_sort_text(volume),
                                size=vdisks.human_size(summary['size']), used=vdisks.human_size(summary['used']),
                                flags=_flags(volume, summary)))
    return joined(*lines) if lines else texts.text('vdisk_none')


async def get_virtual_disk_info(name):
    owner = _owner()
    volume = _find(name, owner)
    summary = next((found for current, found in vdisks.summaries() if current.mount == volume.mount), None)
    if summary is None:
        raise refuse('vdisk_not_found', name=name, names=_visible_names(owner))
    yes, no = texts.text('yes'), texts.text('no')
    return texts.text('vdisk_info', name=volume.name, sort=_sort_text(volume), size=vdisks.human_size(summary['size']),
                      used=vdisks.human_size(summary['used']), cluster=summary['cluster'], cipher=summary['cipher'],
                      visible=yes if volume.visible else no, children=yes if volume.children_visible else no,
                      save_policy=volume.save_policy, flags=_flags(volume, summary))


async def dump_virtual_disk(name, image_path, decrypt=None, compress=None, encryption_key=None, format=None):
    """Образ своего (видимого) диска в файл: формат по расширению или явно; шифрование — `vdisk_images`."""
    owner = _owner()
    volume = _find(name, owner)
    target = (await pathing.locate_async(image_path, pathing.NEW, 'image_path')).path
    decrypt = as_bool('decrypt', decrypt) if decrypt is not None else state.SETTINGS.vdisks.dump_decrypt
    try:
        image_format = vdisk_images.format_of(target, format)
        vdisk_images.check_secrecy(volume, image_format, decrypt, encryption_key)
        data = await vdisk_images.dump(volume, image_format,
                                       compress=as_bool('compress', compress) if compress is not None else False,
                                       key=encryption_key)
    except vdisks.DumpRefused as error:
        raise refuse('vdisk_image', reason=str(error)) from None
    except OSError as error:                            # без имени тома в либе
        raise refuse('vdisk_image', reason=error.strerror or str(error)) from None
    await vdisk_images.write(target, data)
    secrecy = texts.text('vdisk_image_keyed' if encryption_key else 'vdisk_image_open')
    return texts.text('vdisk_dumped', name=volume.name, path=target, size=vdisks.human_size(len(data)),
                      format=image_format, secrecy=secrecy)


async def mount_virtual_disk(image_path, name, encryption_key=None):
    """Поднять свой приватный диск из файла-образа (любого формата — узнаётся по содержимому)."""
    owner = _owner()
    if RESTARTED.get():
        existing = vdisks.by_name(name)
        if existing is not None and existing.owner == owner:
            return texts.text('vdisk_mounted', name=existing.name, size=vdisks.human_size(existing.size))
    source = (await pathing.locate_async(image_path, pathing.EXISTING, 'image_path')).path
    data = await vdisk_images.read(source)
    try:
        volume = await vdisk_images.mount(data, name, sort=vdisks.PRIVATE, owner=owner, key=encryption_key)
    except vdisks.DiskNameError as error:
        raise refuse('vdisk_name', name=name, reason=str(error)) from None
    except FileExistsError as error:
        raise refuse('vdisk_exists', name=name, reason=str(error)) from None
    except vdisks.QuotaExceeded as error:
        raise refuse('vdisk_quota', reason=str(error)) from None
    except OSError as error:                            # без имени тома в либе: оно агенту ничего не говорит
        raise refuse('vdisk_image', reason=error.strerror or str(error)) from None
    return texts.text('vdisk_mounted', name=volume.name, size=vdisks.human_size(volume.size))


# --- регистрация ---

NAME_RU = 'имя диска: буква (Ъ:\\), путь (/vol1) или слово'
NAME_EN = 'disk name: a letter (Ъ:\\), a path (/vol1) or a word'


def _create_arguments(private):
    out = [argument('name', NAME_RU, NAME_EN),
           argument('size', 'объём: байты или с единицей (128MB, 1GB)', 'size: bytes or with a unit (128MB, 1GB)')]
    if private:
        out.append(argument('children_visible', 'видят ли диск твои потомки (true/false); эмиттер — никогда',
                            'whether your descendants see the disk (true/false); the emitter never does'))
    out += [argument('cluster', 'кластер, байты (512–65536)', 'cluster, bytes (512–65536)', optional=True,
                     default=state.SETTINGS.vdisks.cluster),
            argument('encryption', 'шифрование: on или off', 'encryption: on or off', optional=True,
                     default=state.SETTINGS.vdisks.encryption),
            argument('visible', 'виден ли диск в списке дисков (true/false)', 'whether the disk is listed (true/false)',
                     optional=True, default=True),
            argument('save_policy', 'сохранять ли диск в файл при удалении: none или on_delete (нужен dump_path; '
                     'может быть выключено настройками)', 'whether to save the disk to a file when it is deleted: none '
                     'or on_delete (needs dump_path; may be turned off by the settings)', optional=True,
                     default='none'),
            argument('dump_path', 'куда сохранить диск при удалении; формат — по расширению (.vhd, .img, иначе дамп)',
                     'where to save the disk on delete; the format follows the extension (.vhd, .img, else a dump)',
                     optional=True),
            argument('in_snapshot', 'содержимое диска в снимках системы: no, yes или per_context (решает съёмка); '
                     'диски крупнее 16 МБ — только параметры', 'disk content in system snapshots: no, yes or '
                     'per_context (the capture decides); disks above 16 MB — parameters only', optional=True,
                     default='no')]
    return tuple(out)


def descriptors():
    name = argument('name', NAME_RU, NAME_EN)
    params = argument('params', 'что менять: пары ключ=значение через запятую (visible, children_visible, '
                      'save_policy, in_snapshot)', 'what to change: key=value pairs separated by commas (visible, '
                      'children_visible, save_policy, in_snapshot)')
    create_ru = ('Создать приватный виртуальный диск в оперативной памяти (FAT32): файлы на нём читают и пишут все '
                 'файловые тулы по пути вида «Ъ:\\файл» или «/vol1/файл». Диск твой: видят его ты и твои тулы, с '
                 'children_visible — ещё твои потомки; живёт, пока жив ты или (с children_visible) кто-то из твоих '
                 'потомков. Имя настоящего диска или папки — отказ.')
    create_en = ('Create a private virtual disk in RAM (FAT32): every file tool reads and writes files on it by a path '
                 'like «Ъ:\\file» or «/vol1/file». The disk is yours: you and your tools see it, with children_visible '
                 'also your descendants; it lives while you or (with children_visible) any of your descendants live. '
                 'The name of a real drive or folder is refused.')
    shading_ru = ' Близнец-затенитель: если настоящий диск или папка с таким именем есть — виртуальный перехватывает имя.'
    shading_en = ' Shading twin: if a real drive or folder with this name exists, the virtual one takes the name over.'
    global_ru = ('Создать глобальный виртуальный диск в оперативной памяти (FAT32): его видят все агенты. Только по '
                 'прямому разрешению.')
    global_en = ('Create a global virtual disk in RAM (FAT32): every agent sees it. Only with a direct permission.')
    return (
        tool(create_virtual_disk, GROUP_VDISK, create_ru, create_en, _create_arguments(True), reading=False,
             contract=RESTART),
        tool(create_shading_virtual_disk, GROUP_VDISK, create_ru + shading_ru, create_en + shading_en,
             _create_arguments(True), reading=False, contract=RESTART),
        tool(delete_virtual_disk, GROUP_VDISK, 'Удалить свой приватный виртуальный диск со всем содержимым.',
             'Delete your private virtual disk with all its content.', (name,), reading=False, contract=RESTART),
        tool(modify_virtual_disk, GROUP_VDISK, 'Изменить параметры своего приватного диска: видимость в списке, '
             'видимость потомкам, сохранение образа.', 'Change the parameters of your private disk: visibility in the '
             'list, visibility to descendants, image saving.', (name, params), reading=False, contract=RESTART),
        tool(list_virtual_disks, GROUP_VDISK, 'Список видимых тебе виртуальных дисков: имя, сорт, объём, занятость.',
             'The list of virtual disks you can see: name, kind, size, usage.', (context_argument(),), reading=True,
             contract=RESTART),
        tool(get_virtual_disk_info, GROUP_VDISK, 'Сведения о виртуальном диске: объём, занятость, кластер, '
             'шифрование, видимость, сохранение.', 'Details of a virtual disk: size, usage, cluster, encryption, '
             'visibility, saving.', (name,), reading=True, contract=RESTART),
        tool(dump_virtual_disk, GROUP_VDISK, 'Сохранить образ виртуального диска в файл (путь настоящий или на '
             'виртуальном диске). Формат — по расширению: .vhd (Windows монтирует сам), .img (голый том), иначе дамп '
             '(сжатие, шифрование твоим ключом); format задаёт явно. Зашифрованный диск: образ .vhd/.img — только с '
             'decrypt=true; дамп — с decrypt=true (открытый) или с encryption_key (зашифрован им).',
             'Save an image of a virtual disk to a file (a real path or one on a virtual disk). The format follows the '
             'extension: .vhd (Windows mounts it), .img (a bare volume), else a dump (compression, encryption with '
             'your key); format sets it explicitly. An encrypted disk: a .vhd/.img image only with decrypt=true; a '
             'dump with decrypt=true (open) or with encryption_key (encrypted with it).',
             (name, argument('image_path', 'путь файла-образа', 'path of the image file'),
              argument('decrypt', 'сохранить открытым (true/false)', 'save it open (true/false)', optional=True,
                       default=state.SETTINGS.vdisks.dump_decrypt),
              argument('compress', 'сжать дамп (true/false)', 'compress the dump (true/false)', optional=True,
                       default=False),
              argument('encryption_key', 'ключ (пароль) дампа', 'key (password) of the dump', optional=True,
                       secret=True),
              argument('format', 'формат явно: vbdump, img, img-mbr, vhd', 'explicit format: vbdump, img, img-mbr, '
                       'vhd', optional=True)), reading=True, contract=RESTART),
        tool(mount_virtual_disk, GROUP_VDISK, 'Поднять свой приватный виртуальный диск из файла-образа (.vhd, .img '
             'или дамп — узнаётся по содержимому). Зашифрованный дамп — с encryption_key.', 'Mount your private '
             'virtual disk from an image file (.vhd, .img or a dump — recognised by content). An encrypted dump needs '
             'encryption_key.',
             (argument('image_path', 'путь файла-образа', 'path of the image file'), name,
              argument('encryption_key', 'ключ (пароль) зашифрованного дампа', 'key (password) of an encrypted dump',
                       optional=True, secret=True)), reading=True, contract=RESTART),
        tool(create_global_disk, GROUP_VDISK_GLOBAL, global_ru, global_en, _create_arguments(False), reading=False,
             contract=RESTART, direct=True),
        tool(create_shading_global_disk, GROUP_VDISK_GLOBAL, global_ru + shading_ru, global_en + shading_en,
             _create_arguments(False), reading=False, contract=RESTART, direct=True),
        tool(delete_global_disk, GROUP_VDISK_GLOBAL, 'Удалить глобальный виртуальный диск со всем содержимым. Только '
             'по прямому разрешению.', 'Delete a global virtual disk with all its content. Only with a direct '
             'permission.', (name,), reading=False, contract=RESTART, direct=True),
        tool(modify_global_disk, GROUP_VDISK_GLOBAL, 'Изменить параметры глобального диска. Только по прямому '
             'разрешению.', 'Change the parameters of a global disk. Only with a direct permission.', (name, params),
             reading=False, contract=RESTART, direct=True),
    )
