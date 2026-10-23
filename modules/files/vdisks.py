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
from modules.files import feed, state

PRIVATE = 'private'
GLOBAL = 'global'
SORTS = (PRIVATE, GLOBAL)
SAVE_POLICIES = ('none', 'on_delete', 'periodic')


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
#: Шифр нового диска по настройке «вкл / выкл» (арх §13): вкл — умолчание либы.
CIPHERS = {'on': 'shake256', 'off': 'off'}
#: Метка тома FAT32 (11 знаков ASCII).
LABEL = 'FMAOS'


class QuotaExceeded(OSError):
    """Квота дисков §13 исчерпана (агенту — ошибка тула, оператору — оповещение)."""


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
    volumes = state.VDISKS.values_snapshot()
    if size > settings.max_disk_size:
        raise QuotaExceeded(f'the disk size {size} is above the {settings.max_disk_size}-byte ceiling')
    if len(volumes) + 1 > settings.max_disks_per_process:
        raise QuotaExceeded(f'{settings.max_disks_per_process} disks per process at most')
    if sum(volume.size for volume in volumes) + size > settings.max_total_per_process:
        raise QuotaExceeded(f'{settings.max_total_per_process} bytes of disks per process at most')
    if sort == PRIVATE:
        own = [volume for volume in volumes if volume.sort == PRIVATE and volume.owner == owner]
        if len(own) + 1 > settings.max_disks_per_agent:
            raise QuotaExceeded(f'{settings.max_disks_per_agent} private disks per agent at most')
        if sum(volume.size for volume in own) + size > settings.max_total_per_agent:
            raise QuotaExceeded(f'{settings.max_total_per_agent} bytes of private disks per agent at most')


def create(name, size, *, sort, owner=None, cluster=None, encryption=None, children_visible=False, visible=True,
           shading=False, save_policy='none'):
    """Создать диск (тулы, публичная функция, стартовые диски) → `(Volume, затенил ли настоящий)`."""
    settings = state.SETTINGS.vdisks
    mount = mount_of(name)
    if sort not in SORTS:
        raise ValueError(f'sort must be one of {SORTS}, got {sort!r}')
    if save_policy not in SAVE_POLICIES:
        raise ValueError(f'save_policy must be one of {SAVE_POLICIES}, got {save_policy!r}')
    if sort == PRIVATE and owner is None:
        raise ValueError('a private disk needs an owner activity')
    cluster = settings.cluster if cluster is None else cluster
    encryption = settings.encryption if encryption is None else encryption
    if encryption not in CIPHERS:
        raise ValueError(f'encryption must be one of {tuple(CIPHERS)}, got {encryption!r}')
    if state.VDISKS.contains(mount):
        raise FileExistsError(f'a virtual disk named {name!r} already exists')
    real = _real_exists(mount, name)
    if real and not shading:
        raise FileExistsError(f'a real drive or folder named {name!r} exists (a shading disk may cover it)')
    try:
        _check_quotas(sort, owner, size)
    except QuotaExceeded as error:
        state.CTX.kernel_notify_atomic('WARNING', 'files.vdisk_quota_denied', {'disk': name, 'reason': str(error)})
        raise
    library = library_name(mount)
    summary = _run(ACT_CREATE, library, size, cluster, CIPHERS[encryption], LABEL)
    volume = Volume(name=name.strip(), mount=mount, library=library, sort=sort, owner=owner,
                    children_visible=children_visible, visible=visible, shading=real, save_policy=save_policy,
                    size=summary['size'], cluster=summary['cluster'], encryption=encryption)
    if not state.VDISKS.try_add(mount, volume):        # гонка двух создателей одного имени
        _run(ACT_DELETE, library)
        raise FileExistsError(f'a virtual disk named {name!r} already exists')
    return volume, real


def delete(volume):
    """Снести диск: сначала из теневой копии (новые пути уже не ведут на том), потом том актом."""
    state.VDISKS.try_remove(volume.mount)
    try:
        _run(ACT_DELETE, volume.library)
    except FileNotFoundError:
        pass                                            # том уже снесён — цель достигнута


def modify(volume, changes):
    """Изменить параметры тома в теневой копии (видимость, видимость потомкам, политика сохранения)."""
    updated = dataclasses.replace(volume, **changes)
    if not state.VDISKS.try_update(volume.mount, updated, volume):
        raise FileNotFoundError(f'the disk {volume.name!r} changed or was deleted meanwhile')
    return updated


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
