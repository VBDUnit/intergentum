# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`bootstrap_get_root_room` — корневая комната процесса (бутстрап §8): атомарно-быстрая, до создания — `None`."""
from modules.bootstrap import state

NAME = 'bootstrap_get_root_room'
DESCRIPTION = ('Корневая комната процесса, созданная модулем старта (RoomId); до её создания — None. '
               'Атомарно-быстрая: чтение переменной модуля.')


def bootstrap_get_root_room():
    return state.ROOM_ID
