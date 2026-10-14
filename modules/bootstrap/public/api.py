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
    'Затенить интеграцию корневой с каналом процесса (stdout и stdin; у дочернего процесса — канал к родителю): '
    'send=(модуль, функция) — отправка наружу того, что написала корневая; deliver=(модуль, функция) — доставка '
    'сообщения собеседника внутрь; обе по желанию, не дал — штатная. Функции — публичные функции затеняющего модуля: '
    'send(message, base) атомарно-быстрая (зовут под замком ядра: без ожиданий и ввода-вывода), base(message) — '
    'затенённая отправка (штатно — в очередь вывода); deliver(message, base) асинхронная (await base(message); '
    'штатно — в ленту корневой от stdin; пока не вернулась, следующее сообщение не читается). base можно звать '
    '0..n раз, с прежним или изменённым сообщением. Затенений несколько — цепочка, base — предыдущее. Вернуть номер '
    'затенения; снимается restore_stdio_integration или само — при выгрузке затеняющего модуля. Атомарно-быстрая.')
RESTORE_STDIO_INTEGRATION = 'restore_stdio_integration'
RESTORE_STDIO_INTEGRATION_DESCRIPTION = ('Снять затенение решения проекции по номеру, который вернула '
                                         'override_stdio_integration; снято ли (bool). Атомарно-быстрая.')


def get_root_room():
    return state.ROOM_ID


async def start_root_room(root=None):
    from modules.bootstrap.handlers import lifecycle
    return await lifecycle.start_root_room(root)


def override_stdio_integration(send=None, deliver=None):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.bootstrap.handlers import projection
    if send is None and deliver is None:
        raise ValueError('затенять нечего: не дано ни send, ни deliver')
    send = _shadow(send, 'send', FUNCTION_ATOMIC)
    deliver = _shadow(deliver, 'deliver', FUNCTION_ASYNC)
    owners = {shadow.module for shadow in (send, deliver) if shadow is not None}
    caller = _caller_module()
    if caller is not None:
        owners.add(caller)
    return projection.add_override(owners, send, deliver)


def _shadow(pair, side, function_class):
    """Пара «модуль, имя публичной функции» по обязательной процедуре: модуль есть? функция есть? класс? сигнатура
    (два параметра: сообщение и base)? Нет — ошибка вызывающему; `None` — сторона не затеняется."""
    from modules.bootstrap.handlers.lifecycle import parameter_count
    from modules.bootstrap.handlers.projection import Shadow
    if pair is None:
        return None
    if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not all(isinstance(part, str) and part
                                                                        for part in pair):
        raise TypeError(f'{side} — пара (модуль, имя публичной функции), получено {pair!r:.80}')
    module, name = pair
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(module):
        raise LookupError(f'{side}: модуля «{module}» нет')
    info = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(module)}.get(name)
    if info is None:
        raise LookupError(f'{side}: у модуля «{module}» нет публичной функции «{name}»')
    if info.function_class != function_class:
        raise TypeError(f'{side}: «{module}.{name}» класса {info.function_class}, нужен {function_class}')
    if parameter_count(info.signature) != 2:
        raise TypeError(f'{side}: «{module}.{name}{info.signature}» — нужны два параметра (сообщение, base)')
    return Shadow(module, name)


def restore_stdio_integration(number):
    from modules.bootstrap.handlers import projection
    return projection.remove_overrides(lambda entry: entry.number == number) > 0


def _caller_module():
    """Модуль, позвавший публичную функцию: ближайший к вершине кадр контекста действия не этого модуля (`None` —
    позвал хозяин ядра; такое затенение снимается только явно)."""
    own = state.CTX.module_name
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.module is not None and frame.module != own:
            return frame.module
    return None
