# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Виртуальные диски — сторона обёрток (арх files §7, §10, §12, §13; заход 3): теневая копия параметров томов, имя
диска → точка монтирования, видимость приватных дисков, квоты. Внутренняя среда: функции ядра, контекст действия;
внешнего мира и карантина здесь нет — сами тома живут в карантине тел актов (`acts/vdisk.py`).

**Имя диска → точка монтирования.** Имя, похожее на букву диска (`Ъ:\\`, `Ъ:`, `scratch:`), монтируется как диск
Windows: пути `Ъ:\\x` и `Ъ:/x` ведут на том, внутренний путь — `/x`. Имя-путь (`/vol1`) — префикс POSIX: `/vol1/x`.
Иное слово (`scratch`) — как `scratch:`. Сравнение без учёта регистра (FAT32 так сравнивает и внутри тома).
# CANON-QUESTION: арх §7 «имя диска (`Ъ:\\`, `/vol1`, произвольное)» не говорит, куда монтируется произвольное имя.

**Видимость** (карточка `create_virtual_disk`): глобальный — всем; приватный — хозяину (вызывающая активность — та,
что создала) и, при `children_visible`, его потомкам — по родословной вызывающей активности (поле `lineage`,
неизменяемо). Эмиттер не видит никогда. Кадр без активности приватного диска не видит. Невидимый диск для вызывающего
не существует: путь уходит дальше по веткам как обычный (невидимость, не запрет).

**Имя тома в либе** — хеш соли загрузки модуля и точки монтирования: два процесса системы на машине (и два ядра в
одном процессе тестов) не сталкиваются сегментами. Глобальный диск другого процесса подключается по ручке либы, не по
имени (# CANON-QUESTION: откуда другому процессу взять ручку и ключ — отчёт)."""
import dataclasses
import hashlib
import unicodedata

from kernel.entities.activity import TOOL as TOOL_KIND
from kernel.entities.identifiers import RoomId
from modules.files import feed, state
from sync.atomic import Atomic

PRIVATE = 'private'
GLOBAL = 'global'
SORTS = (PRIVATE, GLOBAL)
#: Содержимое диска в снимках мира (арх §4, решённый пункт v26.52): `per_context` — по политике тел контекста съёмки
#: (решение владельца 23.10).
IN_SNAPSHOT = ('no', 'yes', 'per_context')
#: ВРЕМЕННОЕ РЕШЕНИЕ ДО РЕФОРМЫ ЯДРА ПО ОБЯЗАТЕЛЬНЫМ ФУНКЦИЯМ МОДУЛЯ: кадр тома снимается под замком ядра, поэтому
#: тома крупнее этого в снимки не попадают (только параметры).
SNAPSHOT_LIMIT = 16 * 1024 * 1024
SAVE_POLICIES = ('none', 'on_delete')         # periodic снят решением владельца 23.10: свежесть даёт трасса


@dataclasses.dataclass(frozen=True)
class Volume:
    """Параметры тома (теневая копия): показываемое имя, точка монтирования, имя в либе, сорт, хозяин и видимость."""
    name: str
    mount: str
    library: str
    sort: str
    owner: object = None
    children_visible: bool = False
    visible: bool = True
    shading: bool = False
    save_policy: str = 'none'
    size: int = 0
    cluster: int = 0
    encryption: str = 'on'
    room: object = None                 # комната хозяина приватного диска — горизонт его держателей
    dump_path: str | None = None        # куда сохранить диск при удалении (save_policy=on_delete)
    in_snapshot: str = 'no'             # едет ли содержимое в снимки мира: no / yes / per_context
    remote: bool = False                # подключение к глобальному тому головного процесса (хозяин — он)


class DiskNameError(ValueError):
    """Имя диска не годится (пустое, управляющие символы, `..`)."""


def mount_of(name):
    """Имя диска → точка монтирования (без учёта регистра): `ъ:` или `/vol1`."""
    if not isinstance(name, str):
        raise DiskNameError('the disk name must be text')
    text = unicodedata.normalize('NFC', name.strip()).replace('\\', '/')
    if not text or any(ord(char) < 32 for char in text):
        raise DiskNameError(f'the disk name {name!r} is empty or has control characters')
    if text.startswith('/'):
        mount = '/' + '/'.join(part for part in text.split('/') if part)
        if mount == '/' or any(part in ('.', '..') for part in mount.split('/')):
            raise DiskNameError(f'the disk name {name!r} is not a usable path')
        return mount.casefold()
    label = text[:-1] if text.endswith('/') else text
    label = label[:-1] if label.endswith(':') else label
    if not label or '/' in label or ':' in label:
        raise DiskNameError(f'the disk name {name!r} is not a usable drive name')
    return f'{label}:'.casefold()


def library_name(mount):
    """Имя тома в либе (буквы, цифры, до 64 знаков): хеш соли загрузки модуля и точки монтирования."""
    return 'v' + hashlib.sha256((state.VDISK_SALT + mount).encode('utf-8')).hexdigest()[:24]


def display_root(volume):
    """Как показать корень тома агенту: `Ъ:\\` для буквы, `/vol1` для пути."""
    return volume.mount if volume.mount.startswith('/') else volume.name


def split(path):
    """Путь → `(том, путь внутри тома)` по самой длинной точке монтирования, без проверки видимости; не на томе —
    `None`."""
    if not isinstance(path, str) or not path:
        return None
    text = unicodedata.normalize('NFC', path).replace('\\', '/')
    folded = text.casefold()
    best = None
    for mount, volume in state.VDISKS.snapshot():
        if folded == mount or folded.startswith(mount + '/') or (mount.endswith(':') and folded == mount + '/'):
            if best is None or len(mount) > len(best[0].mount):
                inner = '/' + text[len(mount):].lstrip('/')
                best = (volume, _clean_inner(inner))
    return best


def _clean_inner(inner):
    parts = []
    for part in inner.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return '/' + '/'.join(parts)


def acting(activity):
    """Действующее лицо активности: инструментальная активность действует от имени того, кто её вызвал, — подъём по
    эмиттерам до первой не-инструментальной (агент, комната). Тулы агента — его руки: диск агента видят и они."""
    while activity is not None:
        try:
            info = state.CTX.kernel_get_activity_info_atomic(activity)
        except LookupError:
            return None
        if info.kind != TOOL_KIND:
            return activity
        activity = info.emitter_id
    return None


def caller():
    """Действующее лицо вызова (вершина контекста действия с активностью, поднятая до агента) или `None`."""
    return acting(feed._current_activity())


def visible_to(volume, activity):
    """Видит ли активность том (карточка `create_virtual_disk`)."""
    if volume.sort == GLOBAL:
        return True
    if activity is None or volume.owner is None:
        return False
    if activity == volume.owner:
        return True
    if not volume.children_visible:
        return False
    try:
        lineage = state.CTX.kernel_get_activity_info_atomic(activity).lineage
    except LookupError:
        return False
    return any(card.activity_id == volume.owner for card in lineage)


def locate(path):
    """Путь → `(том, путь внутри)`, если том есть и виден вызывающему; иначе `None` (путь идёт дальше по веткам)."""
    hit = split(path)
    if hit is None or not visible_to(hit[0], caller()):
        return None
    return hit


def root_text(volume):
    """Корень тома в каноническом виде пути: `Ъ:` для буквы (с регистром, как дал создатель), `/vol1` для пути."""
    if volume.mount.startswith('/'):
        return '/' + '/'.join(part for part in volume.name.replace('\\', '/').split('/') if part)
    label = volume.name.strip().replace('\\', '/').rstrip('/')
    return label if label.endswith(':') else label + ':'


def canonical(path):
    """Путь на видимом вызывающему томе → канонический вид `Ъ:/внутри` / `/vol1/внутри`; иначе `None` (путь не на
    томе — канонизирует обычная механика). Внутри тома ссылок нет (FAT32), `..` схлопываются в пределах тома."""
    hit = locate(path)
    if hit is None:
        return None
    volume, inner = hit
    if volume.mount.startswith('/') and inner == '/':
        return root_text(volume)                        # `/vol1`, не `/vol1/`
    return root_text(volume) + inner


def by_name(name):
    """Том по имени диска (без проверки видимости) или `None`."""
    try:
        mount = mount_of(name)
    except DiskNameError:
        return None
    found, volume = state.VDISKS.try_get(mount)
    return volume if found else None


def visible_volumes(activity):
    return tuple(volume for volume in state.VDISKS.values_snapshot() if visible_to(volume, activity))


# --- акты томов и операции модуля над дисками ---

ACT_CREATE = 'vdisk.volume.create'
ACT_DELETE = 'vdisk.volume.delete'
ACT_LIST = 'vdisk.volume.list'
ACT_DUMP = 'vdisk.volume.dump'
ACT_LOAD = 'vdisk.volume.load'
ACT_CAPTURE = 'vdisk.volume.capture'
ACT_RESTORE = 'vdisk.volume.restore'
#: Шифр нового диска по настройке «вкл / выкл» (арх §13): вкл — умолчание либы. Смысл шифрования сейчас (решение
#: владельца 23.10): содержимое не видно в байтах памяти и снимков напрямую — небольшое усложнение, не защита: ключ
#: живёт рядом (в процессе, в снимке мира). Потенциально разворачивается в полноценное шифрование со спецключом.
CIPHERS = {'on': 'shake256', 'off': 'off'}
#: Метка тома FAT32 (11 знаков ASCII).
LABEL = 'FMAOS'


class QuotaExceeded(OSError):
    """Квота дисков §13 исчерпана (агенту — ошибка тула, оператору — оповещение)."""


class DumpRefused(ValueError):
    """Образ или сохранение при удалении так сделать нельзя (настройки, ключ, формат)."""


def _run(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


def _real_exists(volume_mount, display):
    """Есть ли настоящий носитель под этим именем (папка `/vol1`, диск `X:` на Windows) — затенение только близнецам."""
    from kernel.acts import names as act_names
    probe = volume_mount if volume_mount.startswith('/') else display.replace('\\', '/').rstrip('/') + '/'
    try:
        return bool(_run(act_names.FS_FILE_EXISTS_ACT_NAME, probe))
    except OSError:
        return False


def _check_quotas(sort, owner, size):
    settings = state.SETTINGS.vdisks
    volumes = [volume for volume in state.VDISKS.values_snapshot() if not volume.remote]   # чужая память — не наша
    if size > settings.max_disk_size:
        raise QuotaExceeded(f'the disk size {size} is above the {settings.max_disk_size}-byte ceiling')
    if len(volumes) + 1 > settings.max_disks_per_process:
        raise QuotaExceeded(f'{settings.max_disks_per_process} disks per process at most')
    if sum(volume.size for volume in volumes) + size > settings.max_total_per_process:
        raise QuotaExceeded(f'{settings.max_total_per_process} bytes of disks per process at most')
    if sort == GLOBAL:                                  # глобальные живут у головного процесса — его счёт и есть машинный
        shared = [volume for volume in volumes if volume.sort == GLOBAL]
        if len(shared) + 1 > settings.max_disks_per_host:
            raise QuotaExceeded(f'{settings.max_disks_per_host} global disks per machine at most')
        if sum(volume.size for volume in shared) + size > settings.max_total_per_host:
            raise QuotaExceeded(f'{settings.max_total_per_host} bytes of global disks per machine at most')
    if sort == PRIVATE:
        own = [volume for volume in volumes if volume.sort == PRIVATE and volume.owner == owner]
        if len(own) + 1 > settings.max_disks_per_agent:
            raise QuotaExceeded(f'{settings.max_disks_per_agent} private disks per agent at most')
        if sum(volume.size for volume in own) + size > settings.max_total_per_agent:
            raise QuotaExceeded(f'{settings.max_total_per_agent} bytes of private disks per agent at most')


def prepare(name, *, sort, owner=None, shading=False, save_policy='none', dump_path=None):
    """Проверки до тома (создание и подъём из образа): имя, сорт, хозяин, политика сохранения, занятость имени,
    настоящий носитель под ним → `(точка монтирования, затеняет ли настоящий)`."""
    mount = mount_of(name)
    if sort not in SORTS:
        raise ValueError(f'sort must be one of {SORTS}, got {sort!r}')
    if save_policy not in SAVE_POLICIES:
        raise ValueError(f'save_policy must be one of {SAVE_POLICIES}, got {save_policy!r}')
    if save_policy == 'on_delete':
        if not state.SETTINGS.vdisks.dump_on_delete:
            raise DumpRefused('saving a disk on delete is turned off in the settings ([vdisks].dump_on_delete)')
        if not dump_path:
            raise DumpRefused('save_policy=on_delete needs dump_path — where to save the disk')
    if sort == PRIVATE and owner is None:
        raise ValueError('a private disk needs an owner activity')
    if state.VDISKS.contains(mount):
        raise FileExistsError(f'a virtual disk named {name!r} already exists')
    real = _real_exists(mount, name)
    if real and not shading:
        raise FileExistsError(f'a real drive or folder named {name!r} exists (a shading disk may cover it)')
    return mount, real


def quotas(name, sort, owner, size):
    """Квоты §13 под объём `size`; исчерпаны — `QuotaExceeded` и оповещение оператору."""
    try:
        _check_quotas(sort, owner, size)
    except QuotaExceeded as error:
        state.CTX.kernel_notify_atomic('WARNING', 'files.vdisk_quota_denied', {'disk': name, 'reason': str(error)})
        raise


def adopt(name, mount, library, summary, *, sort, owner, children_visible, visible, real, save_policy, dump_path,
          encryption, in_snapshot='no'):
    """Живой том (уже в карантине) → теневая копия и учёт держателей → `Volume`; гонка имени или хозяин умер —
    том сносится, ошибка."""
    room = state.CTX.kernel_get_activity_info_atomic(owner).room_id if sort == PRIVATE else None
    volume = Volume(name=name.strip(), mount=mount, library=library, sort=sort, owner=owner,
                    children_visible=children_visible, visible=visible, shading=real, save_policy=save_policy,
                    size=summary['size'], cluster=summary['cluster'], encryption=encryption, room=room,
                    dump_path=dump_path, in_snapshot=in_snapshot)
    if not state.VDISKS.try_add(mount, volume):        # гонка двух создателей одного имени
        _run(ACT_DELETE, library)
        raise FileExistsError(f'a virtual disk named {name!r} already exists')
    if sort == PRIVATE and not track(volume):
        delete(volume)                                  # хозяин умер, пока диск создавался: держать некому
        raise FileNotFoundError(f'the owner of the disk {name!r} is gone')
    if sort == GLOBAL:                                  # том головного процесса: остальные подключатся волной
        from modules.files import tree_scan, vdisk_shared
        vdisk_shared.announce_created(volume)
        tree_scan.roots_changed()                       # публичный диск — корень дерева файлов в кадрах
    return volume


def create(name, size, *, sort, owner=None, cluster=None, encryption=None, children_visible=False, visible=True,
           shading=False, save_policy='none', dump_path=None, in_snapshot='no'):
    """Создать диск (тулы, публичная функция, стартовые диски) → `(Volume, затенил ли настоящий)`."""
    settings = state.SETTINGS.vdisks
    cluster = settings.cluster if cluster is None else cluster
    encryption = settings.encryption if encryption is None else encryption
    if encryption not in CIPHERS:
        raise ValueError(f'encryption must be one of {tuple(CIPHERS)}, got {encryption!r}')
    if in_snapshot not in IN_SNAPSHOT:
        raise ValueError(f'in_snapshot must be one of {IN_SNAPSHOT}, got {in_snapshot!r}')
    mount, real = prepare(name, sort=sort, owner=owner, shading=shading, save_policy=save_policy,
                          dump_path=dump_path)
    quotas(name, sort, owner, size)
    library = library_name(mount)
    summary = _run(ACT_CREATE, library, size, cluster, CIPHERS[encryption], LABEL)
    volume = adopt(name, mount, library, summary, sort=sort, owner=owner, children_visible=children_visible,
                   visible=visible, real=real, save_policy=save_policy, dump_path=dump_path, encryption=encryption,
                   in_snapshot=in_snapshot)
    return volume, real


def delete(volume):
    """Снести диск: сначала из теневой копии и учёта держателей (новые пути уже не ведут на том), потом том актом."""
    state.VDISKS.try_remove(volume.mount)
    state.VDISK_HOLDERS.try_remove(volume.mount)
    try:
        _run(ACT_DELETE, volume.library)                # у подключения — только отцепиться
    except FileNotFoundError:
        pass                                            # том уже снесён — цель достигнута
    if volume.sort == GLOBAL:
        from modules.files import tree_scan
        tree_scan.roots_changed()
    if volume.sort == GLOBAL and not volume.remote:
        from modules.files import vdisk_shared
        vdisk_shared.announce_deleted(volume)


def modify(volume, changes):
    """Изменить параметры тома в теневой копии (видимость, видимость потомкам, политика сохранения)."""
    updated = dataclasses.replace(volume, **changes)
    if not state.VDISKS.try_update(volume.mount, updated, volume):
        raise FileNotFoundError(f'the disk {volume.name!r} changed or was deleted meanwhile')
    if updated.sort == PRIVATE and updated.children_visible != volume.children_visible and not track(updated):
        state.VDISKS.try_remove(updated.mount)              # держателей не осталось — снос, как по смерти
        state.VDISK_DYING.set(updated.mount, updated)
    if updated.sort == GLOBAL and updated.visible != volume.visible:
        from modules.files import tree_scan
        tree_scan.roots_changed()
    return updated


# --- держатели приватного диска (решение владельца 23.10) ---
#
# Приватный диск живёт, пока у него есть держатели: хозяин и — при `children_visible` — любой его потомок в комнате
# хозяина, кто может с диском работать: агент или тул. Вложенная комната диск не держит (решение владельца 23.10): её
# жильцы диск не видят — горизонт комнаты, родословная внутри начинается заново. Потомок часто переживает родителя, и
# диск от этого не умирает. Держатели — неизменяемое множество id в ячейке `Atomic`: синхронные обработчики рождений и
# смертей (`handlers/vdisk_lifecycle.py`) меняют его сравнением-с-обменом, пустое множество — снос.

#: Потолок кругов «обошёл — записал — обошёл снова» при взятии на учёт.
HOLDER_ROUNDS = 100


def _has_ancestor(activity, ancestor):
    try:
        lineage = state.CTX.kernel_get_activity_info_atomic(activity).lineage
    except LookupError:
        return False
    return any(card.activity_id == ancestor for card in lineage)


def holders_now(volume):
    """Держатели приватного тома по реестру ядра сейчас (атомарные функции ядра; без учёта)."""
    ctx = state.CTX
    alive = True
    try:
        ctx.kernel_get_activity_info_atomic(volume.owner)
    except LookupError:
        alive = False
    if not volume.children_visible:
        return frozenset((volume.owner,)) if alive else frozenset()
    if alive:
        try:
            return frozenset((volume.owner,) + tuple(member for member in
                                                     ctx.kernel_get_descendants_atomic(volume.owner)
                                                     if not isinstance(member, RoomId)))
        except LookupError:
            pass                                        # хозяин умер между вопросами — обход по комнате
    try:
        members = ctx.kernel_get_descendants_atomic(volume.room)
    except LookupError:
        return frozenset()
    return frozenset(member for member in members
                     if not isinstance(member, RoomId) and _has_ancestor(member, volume.owner))


def track(volume):
    """Взять приватный том на учёт держателей → есть ли держатели. Учёт заводится ДО обхода: рождения и смерти с этой
    минуты ведёт обработчик; обход повторяется, пока следующий не совпадёт с записанным (родился и умер между двумя
    обходами — итог ноль, не беда)."""
    cell = Atomic(frozenset())
    state.VDISK_HOLDERS.set(volume.mount, cell)
    written = None
    for _round in range(HOLDER_ROUNDS):
        seen = holders_now(volume)
        if seen == written:
            return bool(written)
        cell.set(seen)
        written = seen
    raise RuntimeError(f'the holders of the disk {volume.name!r} change faster than they can be counted '
                       f'({HOLDER_ROUNDS} rounds)')


def change_holders(mount, change):
    """Поменять держателей тома функцией `change(frozenset) → frozenset` (сравнение с обменом) → `(было, стало)`;
    тома на учёте нет — `None`."""
    found, cell = state.VDISK_HOLDERS.try_get(mount)
    if not found:
        return None
    while True:
        old = cell.get()
        new = change(old)
        if new == old or cell.compare_exchange(old, new) == old:
            return old, new


def doom(volume):
    """Держателей не осталось: том уходит из теневой копии и учёта сразу (пути на него больше не ведут), снос актом
    — задачей (`vdisk_images.reap_dying`); под замком ядра актов нет."""
    state.VDISKS.try_remove(volume.mount)
    state.VDISK_HOLDERS.try_remove(volume.mount)
    state.VDISK_DYING.set(volume.mount, volume)



def summaries():
    """Живые видимые тома процесса — акт `vdisk.volume.list` (актуально из карантина, обёртка фильтрует по
    видимости) → кортеж `(Volume, сводка)`."""
    out = []
    for summary in _run(ACT_LIST):
        found, volume = state.VDISKS.try_get(summary['mount'])
        if found:
            out.append((volume, summary))
    return tuple(out)


def list_wrapper(*args, call_body, raise_external_touched):
    """Обёртка `vdisk.volume.list`: из актуального перечня тела — только видимые вызывающему тома, с точкой
    монтирования (через границу акта — простые данные)."""
    activity = caller()
    by_library = {volume.library: volume for volume in state.VDISKS.values_snapshot()}
    out = []
    for summary in call_body(*args):
        volume = by_library.get(summary['volume'])
        if volume is not None and visible_to(volume, activity):
            out.append(dict(summary, mount=volume.mount))
    return out


# --- объёмы ---

UNITS = {'b': 1, 'kb': 1024, 'k': 1024, 'mb': 1024 ** 2, 'm': 1024 ** 2, 'gb': 1024 ** 3, 'g': 1024 ** 3,
         'tb': 1024 ** 4, 't': 1024 ** 4, 'кб': 1024, 'мб': 1024 ** 2, 'гб': 1024 ** 3, 'тб': 1024 ** 4, 'б': 1}


def parse_size(value):
    """Объём текстом или числом → байты: `134217728`, `128MB`, `128 мб`, `1.5GB` (единицы — двоичные); не разобрать —
    `ValueError`."""
    if isinstance(value, int) and not isinstance(value, bool):
        number, unit = value, 'b'
    else:
        text = str(value).strip().casefold().replace(' ', '').replace(',', '.')
        digits = len(text) - len(text.lstrip('0123456789.'))
        number_text, unit = text[:digits], text[digits:] or 'b'
        if not number_text or unit not in UNITS:
            raise ValueError(f'the size {value!r} is not understood')
        number = float(number_text)
    size = int(number * UNITS[unit])
    if size < 1:
        raise ValueError(f'the size {value!r} must be positive')
    return size


def human_size(size):
    for unit, factor in (('TB', 1024 ** 4), ('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):
        if size >= factor:
            value = size / factor
            return f'{value:.0f} {unit}' if value == int(value) else f'{value:.1f} {unit}'
    return f'{size} B'
