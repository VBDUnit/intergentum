# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Установка, снятие и опознание роли (ТЗ 2.5 §2.7; решения архитектора 22.10 Ро2, Ро3, Ро11).

Роли в ядре нет — есть сообщения ленты с ключом `role_filepath`. Установка лежит поверх Grant-API (`grants.py`,
решение архитектора 27.10): набор собирается вне замка (`build/assemble.py`), финал — ОДНА атомарная операция ядра «заменить все сообщения с `role_filepath` по всей ленте
набором; не нашлось — положить набор в начало ленты». Недостроенной личности не бывает ни мгновения; две
одновременные установки — победила последняя целиком (сборка между ними может разойтись как угодно — GIL может быть
выключен, — но замена неделима). Сообщения с `extended_tool` без `role_filepath` переживают смену (задумано).
Снятие — та же операция с пустым набором. Опознание — первое сообщение ленты с `role_filepath`."""
import dataclasses

from modules.roles import names as names_lib
from modules.roles.build import assemble, window

KEY_PATH = 'role_filepath'
KEY_NAME = 'role'


@dataclasses.dataclass(frozen=True)
class Installed:
    """Исход установки: имя и путь роли; `changed=False` — у активности уже была эта роль с этими параметрами, лента не
    тронута."""
    name: str
    path: str
    changed: bool


def _meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


async def set_async(ctx, activity_id, role, params=None, *, author=None, if_changed=False, additional=()):
    """Собрать роль (с доп-ролями) и поставить её активности одной операцией → `Installed`; не роль —
    `RoleBuildError`. Пачки доп-ролей — под своими `role_filepath`, поэтому та же замена по ключу снимает и их: смена
    основной роли без доп-ролей оставляет агента без прежних (решение архитектора 23.10). `if_changed` — идемпотентное
    назначение (канон v26.69): та же роль (путь) с теми же параметрами и тем же составом доп-ролей уже стоит — ничего
    не делать. Сравнение и замена — не одна операция: параллельная смена между ними даст замену или пропуск, но не
    смесь наборов — замена неделима."""
    built = await assemble.build_async(ctx, role, params, author=author, additional=additional,
                                       window=window.of_agent(ctx, activity_id))
    if if_changed and current(ctx, activity_id) == (built.name, built.path, built.params, built.additional):
        return Installed(built.name, built.path, False)
    from modules.roles import grants
    grants.replace_role_pack(ctx, activity_id, built.messages)
    return Installed(built.name, built.path, True)


def remove(ctx, activity_id):
    """Снять роль одной операцией → было ли что снимать."""
    from modules.roles import grants
    return bool(grants.replace_role_pack(ctx, activity_id, ()))


def current(ctx, activity_id):
    """`(имя, путь, параметры, пути доп-ролей)` роли активности или `None`; основная пачка — первой в ленте. Пустой
    `role_filepath` — не роль: так помечены пачки агента без роли (арх навыков §7, v26.122) — их снимает первая же
    установка или снятие роли той же заменой по ключу."""
    found = [message for _message_id, message in ctx.kernel_find_messages_atomic(activity_id, KEY_PATH, None, False)
             if _meta(message, KEY_PATH)]
    if not found:
        return None
    message = found[0]
    return (_meta(message, KEY_NAME), _meta(message, KEY_PATH), _meta(message, assemble.PARAMS_KEY),
            tuple(_meta(message, assemble.ADDITIONAL_KEY) or ()))


def identify(ctx, activity_id):
    """`(имя, путь)` роли активности или `None` — без роли (в том числе агент, собранный без модуля ролей)."""
    found = current(ctx, activity_id)
    return None if found is None else found[:2]


#: Режимы поиска агентов по роли (ТЗ 2.5 §2.11): жильцы комнаты; и вложенных комнат процесса; всё дерево комнат.
FIND_CURRENT = 'current'
FIND_NESTED = 'nested'
FIND_ALL = 'all'
FIND_MODES = (FIND_CURRENT, FIND_NESTED, FIND_ALL)


def find(ctx, room_id, mode, limit, names, path):
    """Агенты с ролью (имя — без учёта регистра из `names`, или путь `path`) → кортеж id, не больше `limit`.
    Обход — жильцы комнаты ядра (вложенная комната для неё — лист); `nested` заходит во вложенные комнаты своего
    процесса, `all` начинает от верхней комнаты дерева. Процессные и контейнерные комнаты не сканируются: их жильцы — в
    другом мире. Между шагами обхода мир меняется (GIL может быть выключен): ответ — честный снимок «на ходу»."""
    from kernel.entities.activity import ISOLATION_LOCAL, AgentActivity, RoomActivity
    if mode not in FIND_MODES:
        raise ValueError(f'режим поиска «{mode}» неизвестен (известны: {", ".join(FIND_MODES)})')
    wanted = {names_lib.key(name) for name in names if names_lib.is_valid(name)}
    if mode == FIND_ALL:
        while True:
            parent = ctx.kernel_find_activity_atomic(room_id)
            if parent is None or parent.room_id is None:
                break
            room_id = parent.room_id
    hits, rooms = [], [room_id]
    while rooms and len(hits) < limit:
        for activity_id in ctx.kernel_get_descendants_atomic(rooms.pop(0)):
            activity = ctx.kernel_find_activity_atomic(activity_id)
            if isinstance(activity, RoomActivity):
                if mode != FIND_CURRENT and activity.isolation == ISOLATION_LOCAL:
                    rooms.append(activity_id)
                continue
            if not isinstance(activity, AgentActivity):
                continue
            role = identify(ctx, activity_id)
            if role is not None and (names_lib.key(role[0]) in wanted or role[1] == path):
                hits.append(activity_id)
                if len(hits) >= limit:
                    break
    return tuple(hits)
