# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образы виртуальных дисков — сторона обёрток (арх §7 `dump_virtual_disk` / `mount_virtual_disk`, §8
`vdisk_dump_pf` / `vdisk_load_pf`, §13 save_policy; решения владельца 23.10). Внутренняя среда: сам образ снимают и
поднимают тела актов `vdisk.volume.dump` / `vdisk.volume.load` (`acts/vdisk.py`), файл пишут и читают обычные акты
`fs.*` — значит, путь образа может быть и настоящим, и на виртуальном диске, со всеми гейтами маршрутизатора.

**Формат** — по расширению пути (`.vhd` — VHD, Windows монтирует сам; `.img` — голый том), явный формат сильнее
расширения (как у сохранения картинки: не указал — по расширению, указал — что указал); иное расширение — свой дамп
либы (сжатие, ключ, проверка целостности). Подъём узнаёт формат по содержимому.

**Шифрование образа.** Ключ живого диска случаен и живёт, пока жив диск, — образ из «сырых зашифрованных секторов»
потом не поднимет никто. Поэтому: образ диска (img, vhd) — всегда открытый (его читает чужой софт): у зашифрованного
диска — только с `decrypt=true`; дамп у зашифрованного диска — либо открытый (`decrypt=true`), либо зашифрованный
ключом, который дал вызывающий (`encryption_key`); ни того, ни другого — отказ с подсказкой (решение владельца 23.10).

**Сохранение при удалении** (`save_policy=on_delete`, путь — `dump_path` при создании): по умолчанию выключено
настройкой (`[vdisks].dump_on_delete`), с потолком размера и числом дампов на агента в час — защита от «создай и
удали миллион раз». Сохраняется открытым образом по расширению пути (ключа при удалении спросить не у кого). Не
удалось — оповещение `files.vdisk_dump_failed`, диск всё равно сносится."""
from kernel.acts import names as act_names
from modules.files import state, vdisks
from modules.files.acts.vdisk import FORMAT_DUMP, FORMATS

#: Расширение → формат образа диска; прочие — свой дамп либы.
EXTENSIONS = {'.vhd': 'vhd', '.img': 'img'}
#: Окно лимита дампов при удалении, секунды.
DUMP_WINDOW = 3600.0


def format_of(path, explicit=None):
    """Формат образа: явный (`vbdump`, `img`, `img-mbr`, `vhd`) — он; иначе по расширению пути."""
    if explicit:
        chosen = str(explicit).strip().casefold().lstrip('.')
        if chosen not in FORMATS:
            raise vdisks.DumpRefused(f'unknown image format {explicit!r}; known: {", ".join(FORMATS)}')
        return chosen
    tail = path.replace('\\', '/').rsplit('/', 1)[-1].casefold()
    for extension, image_format in EXTENSIONS.items():
        if tail.endswith(extension):
            return image_format
    return FORMAT_DUMP


def check_secrecy(volume, image_format, decrypt, key):
    """Правило шифрования образа (см. шапку); нельзя — `DumpRefused` с подсказкой."""
    if decrypt and key:
        raise vdisks.DumpRefused('decrypt=true and encryption_key exclude each other: an image is either open or '
                                 'encrypted with your key')
    if volume.encryption != 'on':
        return
    if image_format != FORMAT_DUMP and not decrypt:
        raise vdisks.DumpRefused(f'a {image_format} image is always open (other software reads it); the disk is '
                                 f'encrypted — pass decrypt=true, or save a dump with your encryption_key')
    if image_format == FORMAT_DUMP and not decrypt and not key:
        raise vdisks.DumpRefused('the disk key lives only while the disk lives: an image encrypted with it could never '
                                 'be mounted again — pass encryption_key (your key) or decrypt=true')


async def dump(volume, image_format, *, compress=False, key=None):
    """Образ тома байтами (акт `vdisk.volume.dump`)."""
    act = state.CTX.kernel_get_act_atomic(vdisks.ACT_DUMP)
    return (await act.run_async(volume.library, image_format, bool(compress), key or None)).value


async def write(path, data):
    """Записать образ обычным актом `fs.file.write` (асинхронный двойник) — маршрутизатор решит, настоящий это путь
    или виртуальный."""
    act = state.CTX.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME))
    await act.run_async(path, data, True)


async def read(path):
    act = state.CTX.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
    return (await act.run_async(path)).value


async def mount(data, name, *, sort, owner=None, key=None, children_visible=False, visible=True):
    """Поднять том из байтов образа (акт `vdisk.volume.load`) → `Volume`. Квоты — по объёму поднятого тома: объём
    сжатого дампа до распаковки неизвестен; не влез — том сносится."""
    mount_point, real = vdisks.prepare(name, sort=sort, owner=owner)
    library = vdisks.library_name(mount_point)
    encryption = state.SETTINGS.vdisks.encryption
    act = state.CTX.kernel_get_act_atomic(vdisks.ACT_LOAD)
    summary = (await act.run_async(data, library, vdisks.CIPHERS[encryption], key or None)).value
    try:
        vdisks.quotas(name, sort, owner, summary['size'])
    except vdisks.QuotaExceeded:
        state.CTX.kernel_get_act_atomic(vdisks.ACT_DELETE).run(library)
        raise
    return vdisks.adopt(name, mount_point, library, summary, sort=sort, owner=owner,
                        children_visible=children_visible, visible=visible, real=real, save_policy='none',
                        dump_path=None, encryption=encryption)


def _take_dump_slot(volume):
    """Лимит дампов при удалении на агента в окне (грубые часы ядра, без актов): есть место — занять → занято ли."""
    limit = state.SETTINGS.vdisks.dump_per_agent_per_hour
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    granted = []

    def update(times):
        fresh = tuple(moment for moment in times if now - moment < DUMP_WINDOW)
        if len(fresh) >= limit:
            return fresh
        granted.append(True)
        return fresh + (now,)

    state.VDISK_DUMPS.get_or_add(volume.owner, tuple)
    state.VDISK_DUMPS.add_or_update(volume.owner, (), update)
    return bool(granted)


def _dump_refusal(volume):
    """Почему сохранение при удалении сейчас не делается (или `None` — делается)."""
    settings = state.SETTINGS.vdisks
    if volume.save_policy != 'on_delete' or not volume.dump_path:
        return None
    if not settings.dump_on_delete:
        return 'saving on delete is turned off in the settings'
    if volume.size > settings.dump_max_size:
        return f'the disk ({volume.size} bytes) is above the {settings.dump_max_size}-byte dump limit'
    if not _take_dump_slot(volume):
        return f'{settings.dump_per_agent_per_hour} dumps on delete per hour at most'
    return ''


async def delete_saving(volume):
    """Снести диск, при save_policy=on_delete — сначала сохранить (в пределах настроек и лимитов)."""
    refusal = _dump_refusal(volume)
    if refusal == '':
        try:
            await write(volume.dump_path, await dump(volume, format_of(volume.dump_path), compress=True))
        except (OSError, ValueError) as error:
            refusal = f'{type(error).__name__}: {error}'
    if refusal:
        state.CTX.kernel_notify_atomic('ERROR', 'files.vdisk_dump_failed',
                                       {'disk': volume.name, 'path': volume.dump_path, 'reason': refusal})
    vdisks.delete(volume)


async def reap_dying():
    """Снести обречённые тома (держателей не осталось) — с сохранением по политике."""
    for mount_point, volume in state.VDISK_DYING.snapshot():
        found, _volume = state.VDISK_DYING.try_remove(mount_point)
        if found:
            await delete_saving(volume)
