# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик запроса `basic_tools.edit` (К-4; ТЗ 2.6 §2.7, ступень 2): дальняя правка или удаление в этом мире.
Активности нет у нас — `{found: false}`; есть — та же локальная функция монтажа (защищённые ключи — по спискам своего
мира, поколение) → `{found: true, ok, text}`. Инициатор держит мировой лок: между «нашли» и «исполнили» никто не
двинулся."""
from kernel.entities.identifiers import Identifier, IdentifierError, MessageId
from modules.basic_tools.lib.common import ACTIVITY_KINDS, find
from modules.basic_tools.tools.feed import OP_DELETE, OP_EDIT, edit_local

NOT_FOUND = {'found': False}


async def on_edit_request(request):
    payload = request.payload
    if not isinstance(payload, dict):
        raise ValueError('нагрузка запроса basic_tools.edit — словарь')
    op = payload.get('op')
    if op not in (OP_EDIT, OP_DELETE):
        raise ValueError(f'операция запроса basic_tools.edit — {OP_EDIT} или {OP_DELETE}, получено {op!r}')
    try:
        activity_id = Identifier.parse(payload.get('activity'), expected=ACTIVITY_KINDS)
        message_id = Identifier.parse(payload.get('message'), expected=(MessageId,))
    except IdentifierError as error:
        raise ValueError(f'идентификаторы запроса basic_tools.edit не разобраны: {error}') from None
    activity = find(activity_id)
    if activity is None:
        return NOT_FOUND
    ok, text = edit_local(activity, message_id, op, payload.get('text') or '', tuple(payload.get('chunks') or ()))
    return {'found': True, 'ok': bool(ok), 'text': text}
