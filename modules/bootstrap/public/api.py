# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля старта (бутстрап §8; вердикты по вопросам 1–2 отчёта 1.14; записка
`design_bootstrap_and_run.md` §3.3). Имена — без имени модуля: адресация — парой «модуль, функция»."""
from modules.bootstrap import state

GET_ROOT_ROOM = 'get_root_room'
GET_ROOT_ROOM_DESCRIPTION = ('Корневая комната процесса, созданная модулем старта (RoomId); до её создания — None. '
                             'Атомарно-быстрая: чтение переменной модуля.')
START_ROOT_ROOM = 'start_root_room'
START_ROOT_ROOM_DESCRIPTION = ('Поднять корневую комнату процесса по воле встроившей программы (ядро-«dll»): корень — '
                               'словарь ключей [root] (kind, name, args, role, task) или None (настройки модуля). '
                               'Идемпотентна: первый вызов создаёт, повторные возвращают ту же комнату; другой '
                               'корень при живой корневой — ошибка. Вернуть RoomId. Асинхронная.')
OVERRIDE_STDIO_INTEGRATION = 'override_stdio_integration'
OVERRIDE_STDIO_INTEGRATION_DESCRIPTION = (
    'Затенить решение «уходит ли сообщение ленты корневой наружу» (в stdout процесса или канал к родителю): '
    'decide(message, base) -> bool, где base(message) — решение, которое затенили (у модуля старта — «автор — сама '
    'корневая»; при нескольких затенениях — решение предыдущего). Свой случай решает сам, чужой отдаёт base. decide '
    'зовут под замком ядра из синхронного обработчика: быстрый, без ожиданий и ввода-вывода. Вернуть номер затенения; '
    'снимается restore_stdio_integration или само — при выгрузке модуля, который его поставил. Атомарно-быстрая.')
RESTORE_STDIO_INTEGRATION = 'restore_stdio_integration'
RESTORE_STDIO_INTEGRATION_DESCRIPTION = ('Снять затенение решения проекции по номеру, который вернула '
                                         'override_stdio_integration; снято ли (bool). Атомарно-быстрая.')


def get_root_room():
    return state.ROOM_ID


async def start_root_room(root=None):
    from modules.bootstrap.handlers import lifecycle
    return await lifecycle.start_root_room(root)


def override_stdio_integration(decide):
    from modules.bootstrap.handlers import projection
    if not callable(decide):
        raise TypeError(f'decide — вызываемое decide(message, base) -> bool, получено {type(decide).__name__}')
    return projection.add_override(_caller_module(), decide)


def restore_stdio_integration(number):
    from modules.bootstrap.handlers import projection
    return projection.remove_overrides(lambda entry_number, _owner: entry_number == number) > 0


def _caller_module():
    """Модуль, позвавший публичную функцию: ближайший к вершине кадр контекста действия не этого модуля (`None` —
    позвал хозяин ядра; такое затенение снимается только явно)."""
    own = state.CTX.module_name
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.module is not None and frame.module != own:
            return frame.module
    return None
