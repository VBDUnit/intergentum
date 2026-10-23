# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизнь приватных дисков (арх §16; решения владельца 23.10): диск живёт, пока у него есть держатели — хозяин и, при
`children_visible`, любой его потомок-агент или потомок-тул в комнате хозяина. Вложенная комната не держит: её жильцы
диск не видят (горизонт). Потомок часто переживает родителя, и диск от этого не умирает.

Учёт ведут синхронные обработчики операций ядра — под замком ядра, ровно по разу на операцию: рождение активности
добавляет её в держатели подходящих томов, смерть убирает; опустело — том обречён (`vdisks.doom`: из теневой копии
сразу). Снос тома — акт, а под замком ядра актов нет: его делает асинхронная задача после удаления (`reap`).

Снос комнаты ядро объявляет одной парой событий на всё дерево (жильцы уходят без своих событий), поэтому перед сносом
(дерево ещё в реестре) решается, какие тома обречены — те, чья комната хозяина лежит в этом дереве, — а применяется
решение после сноса.
# CANON-QUESTION: арх §16 строит жизнь дисков `children_visible=true` на событиях скелетов, которых в ядре нет —
# сделано счётом держателей по решению владельца 23.10; правка канона — в отчёте захода."""
from kernel.entities.identifiers import RoomId
from modules.files import state, vdisk_images, vdisks

#: Рождения активностей (производные события «после» операций создания; восстановление из снимка — те же события).
CREATED = ('after_kernel_create_agent_activity_atomic', 'after_kernel_create_tool_activity_atomic',
           'after_kernel_create_agent_room_atomic', 'after_kernel_create_tool_room_atomic',
           'after_kernel_create_launched_room_atomic')
#: Смерть одной активности.
DELETED = 'after_kernel_delete_activity_atomic'
#: Снос комнаты целиком: «перед» — дерево ещё в реестре; «после» — время сносить тома.
ROOM_DELETING = 'before_kernel_delete_room_long_atomic'
ROOM_DELETED = 'after_kernel_delete_room_long_atomic'


def _tracked():
    return [volume for volume in (state.VDISKS.try_get(mount)[1] for mount in state.VDISK_HOLDERS.keys_snapshot())
            if volume is not None]


def _release(volume, activity_id):
    changed = vdisks.change_holders(volume.mount, lambda ids: ids - {activity_id})
    if changed is not None and changed[0] and not changed[1]:
        vdisks.doom(volume)


def on_activity_created(payload):
    if not state.VDISK_HOLDERS.size():
        return None
    born = payload.activity_id
    if isinstance(born, RoomId):
        return None                             # комната диск не держит: жильцы его не видят
    try:
        info = state.CTX.kernel_get_activity_info_atomic(born)
    except LookupError:
        return None
    ancestors = {card.activity_id for card in info.lineage}
    for volume in _tracked():
        if volume.children_visible and info.room_id == volume.room and volume.owner in ancestors:
            vdisks.change_holders(volume.mount, lambda ids: ids | {born})
    return None


def on_activity_deleted(payload):
    for volume in _tracked():
        _release(volume, payload.activity_id)
    return None


def _inside(room, tree):
    """Комната `room` — это `tree` или лежит в нём (подъём по комнатам-родителям)."""
    while room is not None:
        if room == tree:
            return True
        try:
            room = state.CTX.kernel_get_activity_info_atomic(room).room_id
        except LookupError:
            return False
    return False


#: Решения «перед сносом комнаты» до её «после»: id комнаты → (обречённые тома, остальные тома).
#: Применяются только после сноса: снос, запрещённый чужим вето, тома не трогает.
_ROOM_PLANS = {}


def on_room_deleting(payload):
    tree = payload.activity_id
    doomed, released = [], []
    for volume in _tracked():
        (doomed if _inside(volume.room, tree) else released).append(volume)
    _ROOM_PLANS[tree] = (tuple(doomed), tuple(released))
    return None


def on_room_deleted(payload):
    tree = payload.activity_id
    doomed, released = _ROOM_PLANS.pop(tree, ((), ()))
    for volume in doomed:
        vdisks.doom(volume)                     # комната хозяина ушла целиком — с ней все держатели
    for volume in released:
        _release(volume, tree)                  # комната не держатель — ничего (записи о ней в учёте нет)
    return None


async def reap(payload):
    await vdisk_images.reap_dying()
    return None
