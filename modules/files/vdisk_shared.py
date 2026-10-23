# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глобальные диски между процессами системы (арх §4 «канон владельца»; решения владельца 23.10) — по механике запросов
и рассылок ядра между мирами, не через глобальные переменные (они не канал передачи данных).

**Хозяин диска — процесс, который его создал.** Он объявляет диск волной `files.vdisk_created` (параметры, ручка либы —
имя сегмента, размеры, идентификатор экземпляра, — и ключ) и снос — волной `files.vdisk_deleted`; на запрос
`files.vdisk_list` отвечает перечнем своих глобальных дисков. Другой процесс подключается по ручке и ключу (тот же
сегмент памяти машины): читает и пишет обычными путями, но снести или изменить диск не может; снос хозяином — у
подключения отцепиться (опоздавшая операция получит «диска нет» от либы: флаг «удалён» в сегменте).

Процесс, загрузивший модуль, спрашивает перечень у всего дерева, когда загрузились все модули. Стартовые диски у
каждого процесса свои (`shared=False`). Имя занято своим диском — чужой не подключается
(`files.vdisk_remote_clash`). Комната в контейнере общую память хоста не видит — подключение там не удаётся
(`files.vdisk_attach_failed`).

# CANON-QUESTION: приватные диски между процессами не делятся. Держатель — вложенная комната, в том числе процессная
# (она в реестре хозяина), но видеть диск изнутри комнаты горизонт не даёт: родословная в комнате начинается заново.
# Ключ едет волной по каналам дерева процессов — шифрование тома сейчас небольшое усложнение, не защита."""
from kernel.channels.manager import BROADCAST_ARRIVED, SOURCE_LOCAL
from kernel.modules.model import ALL_MODULES_LOADED
from modules.files import state, vdisks

#: Вид запроса «перечень глобальных дисков» и виды волн (первый сегмент — имя модуля, правило ядра).
LIST_KIND = 'files.vdisk_list'
CREATED_WAVE = 'files.vdisk_created'
DELETED_WAVE = 'files.vdisk_deleted'
#: Дедлайн запроса перечня у дерева, секунды.
LIST_DEADLINE = 10.0

ACT_SHARE = 'vdisk.volume.share'
ACT_ATTACH = 'vdisk.volume.attach'


def _offer(volume):
    shared = state.CTX.kernel_get_act_atomic(ACT_SHARE).run(volume.library).value
    if shared is None:
        return None
    return {'name': volume.name, 'mount': volume.mount, 'library': volume.library, 'visible': volume.visible,
            'encryption': volume.encryption, 'handle': shared['handle'], 'key': shared['key']}


def _owned():
    return [volume for volume in state.VDISKS.values_snapshot()
            if volume.sort == vdisks.GLOBAL and volume.shared and not volume.remote]


def announce_created(volume):
    offer = _offer(volume)
    if offer is not None:
        state.CTX.kernel_broadcast_atomic(CREATED_WAVE, offer)


def announce_deleted(volume):
    state.CTX.kernel_broadcast_atomic(DELETED_WAVE, {'mount': volume.mount, 'library': volume.library})


def attach(offer):
    """Подключить глобальный диск другого процесса по предложению (волна или ответ на перечень)."""
    ctx = state.CTX
    found, existing = state.VDISKS.try_get(offer['mount'])
    if found:
        if existing.library != offer['library']:        # тот же том (свой или уже подключённый) — тихо мимо
            ctx.kernel_notify_atomic('WARNING', 'files.vdisk_remote_clash',
                                     {'disk': offer['name'], 'reason': 'the name is taken by a disk of this process'})
        return None
    try:
        summary = ctx.kernel_get_act_atomic(ACT_ATTACH).run(offer['library'], offer['handle'], offer['key']).value
    except OSError as error:
        ctx.kernel_notify_atomic('WARNING', 'files.vdisk_attach_failed',
                                 {'disk': offer['name'], 'reason': f'{type(error).__name__}: {error}'})
        return None
    volume = vdisks.Volume(name=offer['name'], mount=offer['mount'], library=offer['library'], sort=vdisks.GLOBAL,
                           visible=offer['visible'], size=summary['size'], cluster=summary['cluster'],
                           encryption=offer['encryption'], remote=True)
    if not state.VDISKS.try_add(volume.mount, volume):
        ctx.kernel_get_act_atomic(vdisks.ACT_DELETE).run(volume.library)    # гонка двух подключений — отцепиться
        return None
    return volume


def detach(mount, library):
    found, volume = state.VDISKS.try_get(mount)
    if found and volume.remote and volume.library == library:
        vdisks.delete(volume)


async def on_list(request):
    """Ответ на `files.vdisk_list`: свои глобальные диски с ручками и ключами."""
    return [offer for offer in (_offer(volume) for volume in _owned()) if offer is not None]


async def on_wave(payload):
    if payload.source == SOURCE_LOCAL:
        return None
    if payload.kind == CREATED_WAVE:
        attach(payload.payload)
    elif payload.kind == DELETED_WAVE:
        detach(payload.payload['mount'], payload.payload['library'])
    return None


async def on_ready(payload):
    """Все модули загружены: спросить у дерева процессов перечень глобальных дисков и подключить их."""
    outcome = await state.CTX.kernel_request_module_async(LIST_KIND, None, scope='tree', deadline=LIST_DEADLINE)
    for _world, reply in outcome.replies.items():
        if isinstance(reply, list):
            for offer in reply:
                attach(offer)
    return None
