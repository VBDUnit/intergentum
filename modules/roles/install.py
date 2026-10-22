# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Установка, снятие и опознание роли (ТЗ 2.5 §2.7; решения архитектора 22.10 Ро2, Ро3, Ро11).

Роли в ядре нет — есть сообщения ленты с ключом `role_filepath`. Установка: набор собирается вне замка
(`build/assemble.py`), финал — ОДНА атомарная операция ядра «заменить все сообщения с `role_filepath` по всей ленте
набором; не нашлось — положить набор в начало ленты». Недостроенной личности не бывает ни мгновения; две
одновременные установки — победила последняя целиком (сборка между ними может разойтись как угодно — GIL может быть
выключен, — но замена неделима). Сообщения с `extended_tool` без `role_filepath` переживают смену (задумано).
Снятие — та же операция с пустым набором. Опознание — первое сообщение ленты с `role_filepath`."""
import dataclasses

from modules.roles.build import assemble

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


async def set_async(ctx, activity_id, role, params=None, *, author=None, if_changed=False):
    """Собрать роль и поставить её активности одной операцией → `Installed`; не роль — `RoleBuildError`.
    `if_changed` — идемпотентное назначение (канон v26.69): та же роль (путь) с теми же параметрами уже стоит — ничего
    не делать. Сравнение и замена — не одна операция: параллельная смена между ними даст замену или пропуск, но не
    смесь наборов — замена неделима."""
    built = await assemble.build_async(ctx, role, params, author=author)
    if if_changed and current(ctx, activity_id) == (built.name, built.path, built.params):
        return Installed(built.name, built.path, False)
    ctx.kernel_replace_messages_by_meta_atomic(activity_id, KEY_PATH, built.messages, False, insert_at=0)
    return Installed(built.name, built.path, True)


def remove(ctx, activity_id):
    """Снять роль одной операцией → было ли что снимать."""
    return bool(ctx.kernel_replace_messages_by_meta_atomic(activity_id, KEY_PATH, (), False))


def current(ctx, activity_id):
    """`(имя, путь, параметры)` роли активности или `None`."""
    found = ctx.kernel_find_messages_atomic(activity_id, KEY_PATH, None, False)
    if not found:
        return None
    _message_id, message = found[0]
    return _meta(message, KEY_NAME), _meta(message, KEY_PATH), _meta(message, assemble.PARAMS_KEY)


def identify(ctx, activity_id):
    """`(имя, путь)` роли активности или `None` — без роли (в том числе агент, собранный без модуля ролей)."""
    found = current(ctx, activity_id)
    return None if found is None else found[:2]
