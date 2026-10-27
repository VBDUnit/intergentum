# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глобальные диски — общие для всех процессов системы (арх §4 «канон владельца»; решения владельца 23.10). Работает
на механике запросов и рассылок ядра между мирами, не на глобальных переменных: они не канал передачи данных.

**Хозяин всех глобальных дисков — головной процесс дерева.** Только он создаёт сегменты разделяемой памяти глобальных
дисков, меняет их параметры и сносит их. Любой процесс (и сам головной) просит его запросом `files.vdisk_global` с
охватом «корень»:
- `ensure` — диск с таким именем есть — ничего не создаётся, нет — создаётся (стартовые диски);
- `create`, `delete`, `modify`, `list`.

Ответ несёт предложение: параметры, ручку либы (имя сегмента, размеры, идентификатор экземпляра) и ключ. Попросивший
подключается к тому же сегменту (у головного процесса подключение — это его же том, и оно тихо пропускается).

Остальные процессы узнают о дисках волнами головного: `files.vdisk_created`, `files.vdisk_modified`,
`files.vdisk_deleted`. При снятии диска хозяином подключения отцепляются; опоздавшая операция получает от либы
«диска нет». Процесс, загрузивший модуль, когда загрузились все модули, обеспечивает стартовые диски и подключает
остальные глобальные (`list`).

Квоты «на машину» — у головного: все глобальные диски живут у него. Комната в контейнере общую память хоста не видит —
подключение там не удаётся (`files.vdisk_attach_failed`). Приватные диски живут в процессе своего агента и между
процессами не делятся: TyphonHeavy и safe_shell ходят к файлам трубой через акты процесса системы. Ключ едет по
каналам дерева процессов — шифрование тома сейчас небольшое усложнение, не защита."""
import errno

from kernel.channels.errors import ReplyError
from kernel.channels.manager import BROADCAST_ARRIVED, SOURCE_LOCAL
from kernel.modules.model import ALL_MODULES_LOADED
from modules.files import state, vdisks

#: Вид запроса к головному процессу и виды волн (первый сегмент — имя модуля, правило ядра).
GLOBAL_KIND = 'files.vdisk_global'
CREATED_WAVE = 'files.vdisk_created'
MODIFIED_WAVE = 'files.vdisk_modified'
DELETED_WAVE = 'files.vdisk_deleted'
#: Охват «корень» — головной процесс дерева (у него самого — себе).
SCOPE_ROOT = 'root'
#: Дедлайн запроса к головному, секунды: создание большого диска — разметка FAT32.
REQUEST_DEADLINE = 120.0

ACT_SHARE = 'vdisk.volume.share'
ACT_ATTACH = 'vdisk.volume.attach'

#: Классы ошибок, которые головной процесс возвращает текстом и которые попросивший поднимает снова.
ERRORS = {cls.__name__: cls for cls in (FileExistsError, FileNotFoundError, PermissionError, ValueError, OSError,
                                        vdisks.QuotaExceeded, vdisks.DumpRefused, vdisks.DiskNameError)}


# --- сторона головного процесса ---

def _offer(volume):
    shared = state.CTX.kernel_get_act_atomic(ACT_SHARE).run(volume.library).value
    if shared is None:
        return None
    return {'name': volume.name, 'mount': volume.mount, 'library': volume.library, 'visible': volume.visible,
            'encryption': volume.encryption, 'shading': volume.shading, 'handle': shared['handle'],
            'key': shared['key']}


def _owned():
    return [volume for volume in state.VDISKS.values_snapshot() if volume.sort == vdisks.GLOBAL and not volume.remote]


def _own_by_name(name):
    volume = vdisks.by_name(name)
    return volume if volume is not None and volume.sort == vdisks.GLOBAL and not volume.remote else None


def announce_created(volume):
    offer = _offer(volume)
    if offer is not None:
        state.CTX.kernel_broadcast_atomic(CREATED_WAVE, offer)


def announce_deleted(volume):
    state.CTX.kernel_broadcast_atomic(DELETED_WAVE, {'mount': volume.mount, 'library': volume.library})


def _create(fields):
    volume, _real = vdisks.create(
        fields['name'], fields['size'], sort=vdisks.GLOBAL, cluster=fields.get('cluster'),
        encryption=fields.get('encryption'), visible=fields.get('visible', True), shading=fields.get('shading', False),
        save_policy=fields.get('save_policy', 'none'), dump_path=fields.get('dump_path'),
        in_snapshot=fields.get('in_snapshot', 'no'))
    return volume


async def on_global(request):
    """Обработчик головного процесса: операции над глобальными дисками (см. шапку)."""
    from modules.files import vdisk_images
    fields = request.payload
    operation = fields['op']
    if operation == 'list':
        return [offer for offer in (_offer(volume) for volume in _owned()) if offer is not None]
    if operation == 'create':
        return _offer(_create(fields))          # занятое имя — FileExistsError от vdisks.create
    if operation == 'ensure':
        existing = _own_by_name(fields['name'])
        if existing is None:
            try:
                existing = _create(fields)
            except FileExistsError:             # два процесса обеспечивают один диск разом: второй берёт готовый
                existing = _own_by_name(fields['name'])
                if existing is None:
                    raise
        return _offer(existing)
    volume = _own_by_name(fields['name'])
    if volume is None:
        raise FileNotFoundError(errno.ENOENT, 'No such global disk', fields['name'])
    if operation == 'delete':
        await vdisk_images.delete_saving(volume)
        return True
    if operation == 'modify':
        updated = vdisks.modify(volume, fields['changes'])
        state.CTX.kernel_broadcast_atomic(MODIFIED_WAVE, {'mount': updated.mount, 'library': updated.library,
                                                          'changes': fields['changes']})
        return True
    raise ValueError(f'unknown global disk operation {operation!r}')


# --- сторона попросившего ---

def _raised(error):
    """Ответ-ошибка головного → исключение того же класса (тексты — как прислал головной)."""
    text = str(error)
    name, _sep, reason = text.partition(': ')
    return ERRORS.get(name, OSError)(reason or text)


async def ask(operation, **fields):
    """Запрос головному процессу → его ответ; ошибка головного — исключением того же класса."""
    outcome = await state.CTX.kernel_request_module_async(GLOBAL_KIND, dict(fields, op=operation), scope=SCOPE_ROOT,
                                                          deadline=REQUEST_DEADLINE)
    if not outcome.replies:
        raise TimeoutError('the head process of the system did not answer about global disks')
    (reply,) = outcome.replies.values()
    if isinstance(reply, ReplyError):
        raise _raised(reply)
    return reply


async def create(**fields):
    """Создать глобальный диск у головного и подключиться → `Volume` в этом процессе."""
    return attach(await ask('create', **fields))


async def ensure(**fields):
    """Обеспечить глобальный диск (есть — подключиться, нет — создать у головного и подключиться)."""
    return attach(await ask('ensure', **fields))


def attach(offer):
    """Подключить глобальный диск головного по предложению → `Volume` этого процесса (у самого головного — его том)."""
    if offer is None:
        return None
    ctx = state.CTX
    found, existing = state.VDISKS.try_get(offer['mount'])
    if found:
        if existing.library != offer['library']:        # тот же том (свой или уже подключённый) — тихо мимо
            ctx.kernel_notify_atomic('WARNING', 'files.vdisk_remote_clash',
                                     {'disk': offer['name'], 'reason': 'the name is taken by a disk of this process'})
            return None
        return existing
    try:
        summary = ctx.kernel_get_act_atomic(ACT_ATTACH).run(offer['library'], offer['handle'], offer['key']).value
    except OSError as error:
        ctx.kernel_notify_atomic('WARNING', 'files.vdisk_attach_failed',
                                 {'disk': offer['name'], 'reason': f'{type(error).__name__}: {error}'})
        return None
    volume = vdisks.Volume(name=offer['name'], mount=offer['mount'], library=offer['library'], sort=vdisks.GLOBAL,
                           visible=offer['visible'], shading=offer['shading'], size=summary['size'],
                           cluster=summary['cluster'], encryption=offer['encryption'], remote=True)
    if not state.VDISKS.try_add(volume.mount, volume):
        ctx.kernel_get_act_atomic(vdisks.ACT_DELETE).run(volume.library)    # гонка двух подключений — отцепиться
        return state.VDISKS.try_get(volume.mount)[1]
    from modules.files import tree_scan
    tree_scan.roots_changed()                           # публичный диск — корень дерева файлов в кадрах
    return volume


def detach(mount, library):
    found, volume = state.VDISKS.try_get(mount)
    if found and volume.remote and volume.library == library:
        vdisks.delete(volume)


def apply_modified(mount, library, changes):
    """Изменения параметров глобального тома головного — в теневую копию подключения (волна и ответ на свой запрос
    могут прийти оба: повтор тех же значений — ничего)."""
    for _attempt in range(3):
        found, volume = state.VDISKS.try_get(mount)
        if not found or not volume.remote or volume.library != library:
            return
        if all(getattr(volume, key) == value for key, value in changes.items()):
            return
        try:
            vdisks.modify(volume, changes)
            return
        except FileNotFoundError:
            continue                                    # изменился между чтением и записью — перечитать


async def on_wave(payload):
    if payload.source == SOURCE_LOCAL:
        return None                                     # своя волна: это наш же том
    if payload.kind == CREATED_WAVE:
        attach(payload.payload)
    elif payload.kind == MODIFIED_WAVE:
        apply_modified(payload.payload['mount'], payload.payload['library'], payload.payload['changes'])
    elif payload.kind == DELETED_WAVE:
        detach(payload.payload['mount'], payload.payload['library'])
    return None


async def on_ready(payload):
    """Все модули загружены: обеспечить стартовые диски у головного и подключить остальные глобальные."""
    for disk in state.SETTINGS.vdisks.startup:
        try:
            await ensure(name=disk.name, size=disk.size, cluster=disk.cluster, visible=disk.visible)
        except (OSError, ValueError) as error:
            state.CTX.kernel_notify_atomic('ERROR', 'files.vdisk_startup_failed',
                                           {'disk': disk.name, 'reason': f'{type(error).__name__}: {error}'})
    for offer in await ask('list'):
        attach(offer)
    return None
