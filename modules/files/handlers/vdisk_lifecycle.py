# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизнь приватных дисков (арх §16): приватный диск не переживает своего создателя.

Подписка — асинхронная задача на «перед удалением активности»: снос тома — акт, а под замком ядра (синхронный
обработчик) актов нет. Порядок: диск сначала убирается из теневой копии (новые пути на него уже не ведут), потом том
сносится актом.
# CANON-QUESTION: арх §16 строит жизнь дисков с `children_visible=true` на событиях «активность стала скелетом» /
# «скелет удалён», а в ядре скелетов нет (`kernel_delete_activity_atomic`: «рубить с плеча, дети живут») — диск живёт,
# пока жив создатель; потомки видят его при `children_visible=true`."""
from modules.files import state, vdisks

#: Производное событие «перед» операции удаления активности.
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'


async def on_activity_deleting(payload):
    owner = payload.activity_id
    for volume in state.VDISKS.values_snapshot():
        if volume.sort == vdisks.PRIVATE and volume.owner == owner:
            vdisks.delete(volume)
    return None
