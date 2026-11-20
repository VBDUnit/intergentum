# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик запроса `skills.teach` (ТЗ 2.7 §6.1): дальняя ветка `load_skill_for_interroom` — навык агенту этого мира
даёт модуль навыков этого мира своим каталогом и той же функцией «загрузить навык в активность». Цель у нас не живёт —
`{found: false}`; навыка в нашем каталоге нет — `{found: true, error}`; ответ — словарь замкнутого набора 078; битая
нагрузка — `ValueError` (ядро отдаст инициатору ошибку ответа)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from modules.skills import state, texts
from modules.skills.shelf import catalog
from modules.skills.tools import load

KIND = load.TEACH_KIND
NOT_FOUND = {'found': False}


def _identifier(payload, name):
    try:
        return Identifier.parse(payload.get(name))
    except IdentifierError as error:
        raise ValueError(f'поле «{name}» запроса {KIND} не разобрано: {error}') from None


async def on_teach_request(request):
    payload = request.payload
    if not isinstance(payload, dict) or not isinstance(payload.get('skill'), str):
        raise ValueError(f'нагрузка запроса {KIND} — словарь с «target», «skill», «author»')
    target_id = _identifier(payload, 'target')
    if not isinstance(target_id, AgentActivityId):
        raise ValueError(f'цель запроса {KIND} — id агента')
    target = state.CTX.kernel_find_activity_atomic(target_id)
    if not isinstance(target, AgentActivity):
        return NOT_FOUND
    entry = (state.CATALOG or catalog.EMPTY).find(payload['skill'])
    if entry is None:
        return {'found': True, 'error': texts.text('no_skill', name=payload['skill'])}
    prepared = await load.teach_into(state.CTX, entry, target_id, _identifier(payload, 'author'))
    if prepared.error:
        return {'found': True, 'error': prepared.error}
    if prepared.report:
        return {'found': True, 'noop': False, 'report': prepared.report}
    return {'found': True, 'noop': prepared.noop}
