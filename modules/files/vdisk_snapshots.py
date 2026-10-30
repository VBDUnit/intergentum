# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Виртуальные диски в снимках мира (арх §4 `get_i_state` / `get_p_state` / `restore_state`, решённый пункт v26.52;
решения владельца 23.10).

**Что едет.** Параметры всех томов — всегда (имя, сорт, хозяин, видимость, политики, объём). Содержимое тома — по его
`in_snapshot`: `yes` — всегда, `no` — никогда, `per_context` — по политике тел контекста съёмки: `embed` и `hot_only`
(том всегда в памяти) — едет, `skip` — нет, `limit` — если том влезает в лимит тел контекста (`CaptureInfo.bodies_limit`;
решение владельца 23.10).

**ВРЕМЕННОЕ РЕШЕНИЕ ДО РЕФОРМЫ ЯДРА ПО ОБЯЗАТЕЛЬНЫМ ФУНКЦИЯМ МОДУЛЯ.** Функции состояния модуля зовутся под замком
ядра, а кадр тома — копия его памяти. Поэтому содержимое снимают только тома не больше `vdisks.SNAPSHOT_LIMIT` (16 МБ),
атомарным актом `vdisk.volume.capture`, без сжатия: сырой снимок тома либы и ключ, без которого его не поднять. Тома
крупнее — только параметры. Реформа (тяжёлая часть состояния модуля вне замка) — у головной сессии.

**Ключ — в снимке рядом с содержимым** (решение владельца 23.10): шифрование тома сейчас нужно только затем, чтобы
содержимое не было видно в байтах напрямую, — небольшое усложнение, не защита; снимок — доверенное хранилище.
Потенциально — полноценное шифрование со спецключом (тогда ключ в снимок не кладётся).

**I и P.** I — параметры и содержимое всех подходящих томов. P — `None`, если параметры те же и ни один подходящий том
не менялся (поколение тома либы — цена одного чтения); иначе параметры целиком и содержимое только изменившихся томов.
Цепочку поколений модуль берёт из своих же прошлых состояний (`prev_i`, `prev_p_list`) — памяти на контекст не держит.

**Восстановление.** `restore_state` под замком только запоминает итог цепочки; тома поднимаются вне замка по событию
«загрузка кончилась» (`apply_pending`): том с тем же именем в живом мире заменяется (умолчание канона — «заменять»,
иначе каждая перемотка рожает новый диск), хозяин — по карте переименования загрузки; приватный том, чей хозяин не
влит, не поднимается (`files.vdisk_restore_skipped`)."""
from kernel.entities.identifiers import Identifier
from kernel.snapshots.model import BODIES_EMBED, BODIES_HOT_ONLY, BODIES_LIMIT
from modules.files import state, vdisks

#: Политики тел контекста, при которых содержимое `per_context`-тома едет.
CONTENT_POLICIES = (BODIES_EMBED, BODIES_HOT_ONLY)


def _wanted(volume, capture):
    if volume.size > vdisks.SNAPSHOT_LIMIT:
        return False
    if volume.in_snapshot == 'yes':
        return True
    if volume.in_snapshot != 'per_context':
        return False
    if capture.bodies == BODIES_LIMIT:
        return capture.bodies_limit is not None and volume.size <= capture.bodies_limit
    return capture.bodies in CONTENT_POLICIES


def _own_volumes():
    """Тома этого процесса: подключения к дискам других процессов снимает их хозяин (канон владельца, арх §4)."""
    return [volume for volume in state.VDISKS.values_snapshot() if not volume.remote]


def _text(identifier):
    return None if identifier is None else identifier.value


def _params(volume):
    return {'name': volume.name, 'mount': volume.mount, 'sort': volume.sort, 'owner': _text(volume.owner),
            'children_visible': volume.children_visible, 'visible': volume.visible, 'shading': volume.shading,
            'save_policy': volume.save_policy, 'size': volume.size, 'cluster': volume.cluster,
            'encryption': volume.encryption, 'dump_path': volume.dump_path, 'in_snapshot': volume.in_snapshot}


def _capture(volume, known_generation):
    return state.CTX.kernel_get_act_atomic(vdisks.ACT_CAPTURE).run(volume.library, known_generation).value


def _fold(i_state, p_states):
    """Итог цепочки своих состояний → `(параметры томов, {точка: последнее содержимое})`."""
    volumes, images = [], {}
    for part in (i_state,) + tuple(p_states):
        if part is None or 'volumes' not in part:
            continue                                    # кадр без дисков (только дерево файлов): диски не менялись
        volumes = part['volumes']
        images.update(part['images'])
    return volumes, images


def i_state(capture):
    volumes = _own_volumes()
    if not volumes:
        return None
    images = {}
    for volume in volumes:
        if _wanted(volume, capture):
            content = _capture(volume, None)
            if content is not None:
                images[volume.mount] = content
    return {'volumes': [_params(volume) for volume in volumes], 'images': images}


def p_state(capture, prev_i, prev_p_list):
    known_volumes, known_images = _fold(prev_i, prev_p_list)
    volumes = _own_volumes()
    params = [_params(volume) for volume in volumes]
    images = {}
    for volume in volumes:
        if _wanted(volume, capture):
            seen = known_images.get(volume.mount)
            content = _capture(volume, None if seen is None else seen['generation'])
            if content is not None and 'image' in content:
                images[volume.mount] = content
    if params == known_volumes and not images:
        return None
    return {'volumes': params, 'images': images}


def restore(i_state_value, p_states):
    """Под замком ядра: только запомнить итог цепочки — тома поднимет `apply_pending` вне замка."""
    volumes, images = _fold(i_state_value, p_states)
    state.VDISK_RESTORE.set((tuple(volumes), images) if volumes else None)


def _identifier(text, renames):
    if text is None:
        return None
    renamed = renames.get(text)
    return renamed if renamed is not None else Identifier.parse(text)


def _alive(activity):
    try:
        state.CTX.kernel_get_activity_info_atomic(activity)
    except LookupError:
        return False
    return True


async def apply_pending(payload):
    """По «загрузка кончилась»: поднять тома снимка, заменяя живые с теми же именами."""
    pending = state.VDISK_RESTORE.exchange(None)
    if pending is None:
        return None
    volumes, images = pending
    ctx = state.CTX
    for params in volumes:
        owner = _identifier(params['owner'], payload.renames)
        if params['sort'] == vdisks.PRIVATE and (owner is None or not _alive(owner)):
            ctx.kernel_notify_atomic('WARNING', 'files.vdisk_restore_skipped',
                                     {'disk': params['name'], 'reason': 'the owner is not in the loaded world'})
            continue
        found, live = state.VDISKS.try_get(params['mount'])
        library = vdisks.library_name(params['mount'])
        content = images.get(params['mount'])
        try:
            if found:
                vdisks.delete(live)        # снос живого тома — тоже часть подъёма: отказ ОС — отказ этого тома
            if content is not None:
                act = ctx.kernel_get_act_atomic(vdisks.ACT_RESTORE)
                summary = (await act.run_async(content['image'], library, content['key'])).value
            else:
                summary = ctx.kernel_get_act_atomic(vdisks.ACT_CREATE).run(
                    library, params['size'], params['cluster'], vdisks.CIPHERS[params['encryption']],
                    vdisks.LABEL).value
            vdisks.adopt(params['name'], params['mount'], library, summary, sort=params['sort'], owner=owner,
                         children_visible=params['children_visible'], visible=params['visible'],
                         real=params['shading'], save_policy=params['save_policy'], dump_path=params['dump_path'],
                         encryption=params['encryption'], in_snapshot=params['in_snapshot'])
        except (OSError, ValueError) as error:
            ctx.kernel_notify_atomic('ERROR', 'files.vdisk_restore_failed',
                                     {'disk': params['name'], 'reason': f'{type(error).__name__}: {error}'})
    return None
