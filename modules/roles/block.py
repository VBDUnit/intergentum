# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Заблокировать все права» агента (решение владельца 30.10; письмо сессии gui 30.10). Блокировка — сообщение-право в
ленте агента с запретом-маской всех тулов (`tool: "*"`, `deny: true`; распознаватель: запрет где угодно по родословной
сильнее любого права — значит, и у потомков агента) и меткой модуля `tools_blocked`. Снятие — убрать это сообщение.
Признак «заблокировано» — по ленте агента, не по переменной модуля (догма 4 плашки модулей).

Обе операции — одной атомарной операцией ядра «заменить сообщения по ключу меты» (как ролевая пачка): повтор блокировки
не кладёт второе сообщение, гонки «проверил — записал» нет. Сообщение не будит агента и не уходит в пересылку и сжатие
— метки как у прав роли."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.roles.build import assemble, rights

BLOCK_KEY = 'tools_blocked'
ALL_TOOLS = '*'


def is_blocked(ctx, activity_id):
    return bool(ctx.kernel_find_messages_atomic(activity_id, BLOCK_KEY, None, False))


def _message(ctx, author):
    message = Message((TextChunk(rights.deny_text(ctx, ALL_TOOLS)),), author=author)
    message.meta.set_many(AREA_GLOBAL, [('type', assemble.TYPE_TOOL), ('compress.disable', 1), ('no_forward', True)])
    message.meta.set_many(AREA_SEMILOCAL, [(BLOCK_KEY, True)])
    return message


def block(ctx, activity_id, author=None):
    """Заблокировать → была ли блокировка новой (`False` — уже стояла)."""
    removed = ctx.kernel_replace_messages_by_meta_atomic(activity_id, BLOCK_KEY, (_message(ctx, author),), False,
                                                         insert_at=0)
    return not removed


def unblock(ctx, activity_id):
    """Снять блокировку → было ли что снимать."""
    return bool(ctx.kernel_replace_messages_by_meta_atomic(activity_id, BLOCK_KEY, (), False))
