# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики запросов `roles.assign`, `roles.revoke`, `roles.block`, `roles.unblock` (ТЗ 2.5 §2.9; блокировка — решение
владельца 30.10): дальняя ветка межкомнатных близнецов — роль
ставит и снимает модуль ролей мира цели своими файлами. Цель у нас не живёт — `{found: false}`; ответ — словарь
замкнутого набора 078; битая нагрузка — `ValueError` (ядро отдаст инициатору ошибку ответа)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from modules.roles import block, install, state
from modules.roles.build.errors import RoleBuildError

NOT_FOUND = {'found': False}


def _payload(request, kind):
    payload = request.payload
    if not isinstance(payload, dict):
        raise ValueError(f'нагрузка запроса {kind} — словарь, получено {type(payload).__name__}')
    return payload


def _identifier(payload, name, kind):
    try:
        return Identifier.parse(payload.get(name))
    except IdentifierError as error:
        raise ValueError(f'поле «{name}» запроса {kind} не разобрано: {error}') from None


def _agent(payload, kind):
    target_id = _identifier(payload, 'target', kind)
    if not isinstance(target_id, AgentActivityId):
        raise ValueError(f'цель запроса {kind} — id агента')
    target = state.CTX.kernel_find_activity_atomic(target_id)
    return target if isinstance(target, AgentActivity) else None


async def on_assign_request(request):
    kind = 'roles.assign'
    payload = _payload(request, kind)
    target = _agent(payload, kind)
    if target is None:
        return NOT_FOUND
    params = payload.get('params')
    if params is not None and not isinstance(params, dict):
        raise ValueError(f'поле «params» запроса {kind} — словарь')
    additional = payload.get('additional') or []
    if not isinstance(additional, list) or not all(isinstance(item, str) for item in additional):
        raise ValueError(f'поле «additional» запроса {kind} — список строк')
    try:
        done = await install.set_async(state.CTX, target.id, payload.get('role'), params,
                                       author=_identifier(payload, 'author', kind), if_changed=True,
                                       additional=tuple(additional))
    except RoleBuildError as error:
        return {'found': True, 'error': str(error)}
    return {'found': True, 'name': done.name, 'path': done.path, 'changed': done.changed}


async def on_revoke_request(request):
    kind = 'roles.revoke'
    target = _agent(_payload(request, kind), kind)
    if target is None:
        return NOT_FOUND
    before = install.identify(state.CTX, target.id)
    removed = install.remove(state.CTX, target.id)
    return {'found': True, 'removed': removed, 'role': before[0] if before else ''}


async def on_block_request(request):
    kind = 'roles.block'
    payload = _payload(request, kind)
    target = _agent(payload, kind)
    if target is None:
        return NOT_FOUND
    return {'found': True, 'changed': block.block(state.CTX, target.id, _identifier(payload, 'author', kind))}


async def on_unblock_request(request):
    kind = 'roles.unblock'
    target = _agent(_payload(request, kind), kind)
    if target is None:
        return NOT_FOUND
    return {'found': True, 'changed': block.unblock(state.CTX, target.id)}
