# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля старта (бутстрап §8; вердикты архитектора по вопросам 1–2 отчёта 1.14). Имена — без
имени модуля: адресация — парой «модуль, функция»."""
from modules.bootstrap import state

GET_ROOT_ROOM = 'get_root_room'
GET_ROOT_ROOM_DESCRIPTION = ('Корневая комната процесса, созданная модулем старта (RoomId); до её создания — None. '
                             'Атомарно-быстрая: чтение переменной модуля.')
START_ROOT_ROOM = 'start_root_room'
START_ROOT_ROOM_DESCRIPTION = ('Поднять корневую комнату процесса по воле встроившей программы (ядро-«dll»): корень — '
                               'словарь ключей [root] (kind, name, args, role, task) или None (настройки модуля). '
                               'Идемпотентна: первый вызов создаёт, повторные возвращают ту же комнату; другой '
                               'корень при живой корневой — ошибка. Вернуть RoomId. Асинхронная.')


def get_root_room():
    return state.ROOM_ID


async def start_root_room(root=None):
    from modules.bootstrap.handlers import lifecycle
    return await lifecycle.start_root_room(root)
