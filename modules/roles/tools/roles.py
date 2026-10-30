# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы ролей (ТЗ 2.5 §2.9; арх модуля §7, канон v26.69): список, своя роль, роль другого агента своей комнаты и
межкомнатные близнецы, опознание, поиск по роли; блокировка всех прав агента и её снятие (решение владельца 30.10 —
пункт меню агента в GUI; `block.py`).

Пары «свой / чужой» зовут общие функции (`_assign`, `_revoke`) с разной обвязкой цели (DRY). Тулы без `_interroom`
видят только свою комнату (граница — горизонт); межкомнатные близнецы — та же функция без проверки границы и с дальней
веткой: цели в этом мире нет — запрос слоя запросов ядра `roles.assign` / `roles.revoke` всем мирам дерева, роль ставит
модуль ролей мира цели своими файлами. Повтор той же роли с теми же параметрами и снятие несуществующей роли — ответ с
`tool_noop=true`. Снапшот-контракт всех — РЕСТАРТ (установка — атомарная замена, повтор безвреден; чтения
идемпотентны)."""
from kernel.channels import RequestError
from kernel.entities.activity import AgentActivity
from modules.roles import block, catalog, install, state, texts
from modules.roles.build.errors import RoleBuildError
from modules.roles.tools.common import (ADDITIONAL_ARGUMENT, argument, local_target, me, noop_answer, parse_additional,
                                       parse_params, parse_target)

GROUP = 'roles'
TIMEOUT = 600
ONLY_DIRECT = (('only_direct_resolution', True),)
ASSIGN_KIND = 'roles.assign'
REVOKE_KIND = 'roles.revoke'
BLOCK_KIND = 'roles.block'
UNBLOCK_KIND = 'roles.unblock'

ROLE_ARGUMENT = argument('role', 'роль: имя или абсолютный путь файла роли в папке модуля',
                         'the role: a name or an absolute path of a role file in a module folder')
PARAMS_ARGUMENT = argument('params', 'параметры роли строгим YAML-отображением (task и др.)',
                           'role parameters as a YAML mapping (task and others)', optional=True)
TARGET_ARGUMENT = argument('target_activity_id', 'id агента', 'the agent id')
CONTEXT_ARGUMENT = argument('context', 'зачем', 'what for', optional=True)


# --- общие тела пар ---

async def _assign(target_id, role, params, additional, *, interroom):
    ctx, me_activity = state.CTX, me()
    target, refusal = await local_target(target_id, me_activity, interroom=interroom)
    if refusal is not None:
        return refusal
    if target is None:
        return await _far(ASSIGN_KIND, {'target': target_id.value, 'role': role, 'params': params,
                                        'additional': list(additional), 'author': me_activity.id.value}, target_id)
    try:
        done = await install.set_async(ctx, target.id, role, params, author=me_activity.id, if_changed=True,
                                       additional=additional)
    except RoleBuildError as error:
        return await texts.say(ctx, 'refused_role', reason=error)
    return await _assigned_answer(me_activity, done.name, target.id.value, done.changed)


async def _assigned_answer(me_activity, role, target, changed):
    if changed:
        return await texts.say(state.CTX, 'assigned', role=role, target=target)
    return noop_answer(me_activity, await texts.say(state.CTX, 'assigned_same', role=role, target=target))


async def _revoke(target_id, *, interroom):
    ctx, me_activity = state.CTX, me()
    target, refusal = await local_target(target_id, me_activity, interroom=interroom)
    if refusal is not None:
        return refusal
    if target is None:
        return await _far(REVOKE_KIND, {'target': target_id.value}, target_id)
    return await _revoked_answer(me_activity, install.identify(ctx, target.id), install.remove(ctx, target.id),
                                 target.id.value)


async def _revoked_answer(me_activity, before, removed, target):
    if removed and before is not None:
        return await texts.say(state.CTX, 'revoked', role=before[0], target=target)
    return noop_answer(me_activity, await texts.say(state.CTX, 'revoked_none', target=target))


async def _far(kind, payload, target_id):
    """Дальняя ветка межкомнатного близнеца: запрос всем мирам дерева; ответ мира, где цель нашлась, — ответ тула."""
    ctx, me_activity = state.CTX, me()
    seconds = state.SETTINGS.interroom.reply_timeout_sec
    try:
        outcome = await ctx.kernel_request_module_async(kind, payload, scope='tree', deadline=seconds)
    except RequestError as error:
        return await texts.say(ctx, 'refused_request', error=error)
    for reply in outcome.replies.values():
        if not isinstance(reply, dict) or not reply.get('found'):
            continue
        if reply.get('error'):
            return await texts.say(ctx, 'refused_role', reason=reply['error'])
        if kind == ASSIGN_KIND:
            return await _assigned_answer(me_activity, reply['name'], target_id.value, reply['changed'])
        if kind in (BLOCK_KIND, UNBLOCK_KIND):
            return await _blocking_answer(me_activity, kind, reply['changed'], target_id.value)
        before = (reply['role'],) if reply.get('role') else None
        return await _revoked_answer(me_activity, before, reply['removed'], target_id.value)
    silent = [str(source) for source in outcome.missing] + ([f'+{outcome.pending}'] if outcome.pending else [])
    if silent:
        return await texts.say(ctx, 'refused_silent', target=target_id.value, seconds=seconds, silent=', '.join(silent))
    return await texts.say(ctx, 'refused_not_anywhere', target=target_id.value)


async def _blocking(kind, target_text):
    """Общее тело пары «заблокировать / снять блокировку»: цель — агент любой комнаты любого мира дерева."""
    target_id, refusal = await parse_target(target_text)
    if refusal is not None:
        return refusal
    ctx, me_activity = state.CTX, me()
    target, refusal = await local_target(target_id, me_activity, interroom=True)
    if refusal is not None:
        return refusal
    if target is None:
        return await _far(kind, {'target': target_id.value, 'author': me_activity.id.value}, target_id)
    changed = block.block(ctx, target.id, me_activity.id) if kind == BLOCK_KIND else block.unblock(ctx, target.id)
    return await _blocking_answer(me_activity, kind, changed, target.id.value)


async def _blocking_answer(me_activity, kind, changed, target):
    key = 'blocked' if kind == BLOCK_KIND else 'unblocked'
    if changed:
        return await texts.say(state.CTX, key, target=target)
    return noop_answer(me_activity, await texts.say(state.CTX, key + '_same', target=target))


# --- тулы ---

async def list_roles(search_working_dir=None, context=None):
    found = await catalog.scan_async(state.CTX, (search_working_dir or '').strip().lower() == 'true')
    language = state.SETTINGS.descriptions.inference_language
    lines = [f'- {entry.address}: {entry.description.get(language) or entry.description["en"]}' for entry in found.roles]
    return '\n'.join(lines) if lines else await texts.say(state.CTX, 'roles_none')


async def set_role(role, params=None, additional_roles=None):
    ctx, me_activity = state.CTX, me()
    values, refusal = await parse_params(params)
    if refusal is not None:
        return refusal
    additional, refusal = await parse_additional(additional_roles)
    if refusal is not None:
        return refusal
    try:
        done = await install.set_async(ctx, me_activity.emitter_id, role, values, author=me_activity.id,
                                       if_changed=True, additional=additional)
    except RoleBuildError as error:
        return await texts.say(ctx, 'refused_role', reason=error)
    if done.changed:
        return await texts.say(ctx, 'set', role=done.name)
    return noop_answer(me_activity, await texts.say(ctx, 'set_same', role=done.name))


async def assign_role(target_activity_id, role, params=None, additional_roles=None):
    return await _assign_body(target_activity_id, role, params, additional_roles, interroom=False)


async def assign_role_interroom(target_activity_id, role, params=None, additional_roles=None):
    return await _assign_body(target_activity_id, role, params, additional_roles, interroom=True)


async def _assign_body(target_text, role, params, additional_roles, *, interroom):
    target_id, refusal = await parse_target(target_text)
    if refusal is not None:
        return refusal
    values, refusal = await parse_params(params)
    if refusal is not None:
        return refusal
    additional, refusal = await parse_additional(additional_roles)
    if refusal is not None:
        return refusal
    return await _assign(target_id, role, values, additional, interroom=interroom)


async def remove_role(context=None):
    ctx, me_activity = state.CTX, me()
    before = install.identify(ctx, me_activity.emitter_id)
    if install.remove(ctx, me_activity.emitter_id) and before is not None:
        return await texts.say(ctx, 'removed', role=before[0])
    return noop_answer(me_activity, await texts.say(ctx, 'removed_none'))


async def revoke_role(target_activity_id):
    return await _revoke_body(target_activity_id, interroom=False)


async def revoke_role_interroom(target_activity_id):
    return await _revoke_body(target_activity_id, interroom=True)


async def _revoke_body(target_text, *, interroom):
    target_id, refusal = await parse_target(target_text)
    if refusal is not None:
        return refusal
    return await _revoke(target_id, interroom=interroom)


async def block_tools_interroom(target_activity_id):
    return await _blocking(BLOCK_KIND, target_activity_id)


async def unblock_tools_interroom(target_activity_id):
    return await _blocking(UNBLOCK_KIND, target_activity_id)


async def get_role(context=None):
    found = install.identify(state.CTX, me().emitter_id)
    if found is None:
        return await texts.say(state.CTX, 'own_none')
    return await texts.say(state.CTX, 'own_role', role=found[0], path=found[1])


async def get_agent_role(target_activity_id):
    target_id, refusal = await parse_target(target_activity_id)
    if refusal is not None:
        return refusal
    target, refusal = await local_target(target_id, me(), interroom=False)
    if refusal is not None:
        return refusal
    found = install.identify(state.CTX, target.id)
    if found is None:
        return await texts.say(state.CTX, 'agent_none', target=target.id.value)
    return await texts.say(state.CTX, 'agent_role', target=target.id.value, role=found[0], path=found[1])


async def find_agents_by_role(role, max_results=None):
    ctx, me_activity = state.CTX, me()
    limit = state.SETTINGS.search.max_results
    if max_results is not None:
        if not max_results.strip().isdigit() or int(max_results) < 1:
            return await texts.say(ctx, 'refused_max', value=max_results)
        limit = int(max_results)
    found = await catalog.scan_async(ctx, True)
    entry = found.find(role)
    names = (role, entry.name) if entry is not None else (role,)
    hits = [f'- {activity_id.value}: {install.identify(ctx, activity_id)[0]}'
            for activity_id in install.find(ctx, me_activity.room_id, install.FIND_CURRENT, limit, names,
                                            entry.path if entry is not None else None)]
    return '\n'.join(hits) if hits else await texts.say(ctx, 'found_none', role=role)


def _tool(name, body, ru, en, arguments=(), *, external=False, meta=()):
    return dict(name=name, description={'ru': ru, 'en': en}, arguments=arguments, group=GROUP, external=external,
                meta=meta, required=False, default_timeout=TIMEOUT), body


TOOLS = (
    _tool('list_roles', list_roles, 'Список доступных ролей: адрес и описание — что умеет и когда брать.',
          'List the available roles: the address and the description — what it does and when to use it.',
          (argument('search_working_dir', 'искать и в рабочей папке (true/false; если включено оператором)',
                    'search the working folder too (true/false; if enabled by the operator)', optional=True),
           CONTEXT_ARGUMENT), external=True),
    _tool('set_role', set_role, 'Сменить роль себе: прежняя снимается целиком, ставится указанная.',
          'Change your own role: the previous one is removed entirely, the given one is set.',
          (ROLE_ARGUMENT, PARAMS_ARGUMENT, ADDITIONAL_ARGUMENT), external=True),
    _tool('assign_role', assign_role, 'Сменить роль другому агенту своей комнаты.',
          'Change the role of another agent of your room.',
          (TARGET_ARGUMENT, ROLE_ARGUMENT, PARAMS_ARGUMENT, ADDITIONAL_ARGUMENT),
          external=True, meta=ONLY_DIRECT),
    _tool('assign_role_interroom', assign_role_interroom,
          'Сменить роль агенту любой комнаты любого мира дерева.',
          'Change the role of an agent of any room of any world of the tree.',
          (TARGET_ARGUMENT, ROLE_ARGUMENT, PARAMS_ARGUMENT, ADDITIONAL_ARGUMENT), external=True, meta=ONLY_DIRECT),
    _tool('remove_role', remove_role, 'Снять свою роль (права роли уходят, делегированные остаются).',
          'Remove your own role (the role rights go away, delegated rights stay).', (CONTEXT_ARGUMENT,)),
    _tool('revoke_role', revoke_role, 'Снять роль другого агента своей комнаты.',
          'Remove the role of another agent of your room.', (TARGET_ARGUMENT,), meta=ONLY_DIRECT),
    _tool('revoke_role_interroom', revoke_role_interroom, 'Снять роль агента любой комнаты любого мира дерева.',
          'Remove the role of an agent of any room of any world of the tree.', (TARGET_ARGUMENT,), external=True,
          meta=ONLY_DIRECT),
    _tool('block_tools_interroom', block_tools_interroom,
          'Заблокировать все права агента любой комнаты: запрет всех тулов в его ленте сильнее любого права '
          '(и у его потомков). Снимает unblock_tools_interroom.',
          'Block all rights of an agent of any room: a deny of all tools in its feed beats any right (for its '
          'descendants too). unblock_tools_interroom takes it off.', (TARGET_ARGUMENT,), external=True,
          meta=ONLY_DIRECT),
    _tool('unblock_tools_interroom', unblock_tools_interroom,
          'Снять блокировку всех прав агента любой комнаты.', 'Take off the block of all rights of an agent of any room.',
          (TARGET_ARGUMENT,), external=True, meta=ONLY_DIRECT),
    _tool('get_role', get_role, 'Какая у тебя роль (имя и файл); нет — «без роли».',
          'What your role is (name and file); none — «no role».', (CONTEXT_ARGUMENT,)),
    _tool('get_agent_role', get_agent_role, 'Какая роль у другого агента своей комнаты.',
          'What role another agent of your room has.', (TARGET_ARGUMENT,)),
    _tool('find_agents_by_role', find_agents_by_role, 'Найти агентов своей комнаты с этой ролью.',
          'Find the agents of your room with this role.',
          (argument('role', 'роль: имя или путь', 'the role: a name or a path'),
           argument('max_results', 'не больше стольких', 'at most this many', optional=True)), external=True),
)

def _bodies():
    from modules.roles.tools import agents
    return {descriptor['name']: body for descriptor, body in TOOLS + agents.TOOLS}


def restart_body(tool_activity):
    """Тело воскрешённой из снимка активности — рестарт с аргументами записи (снапшот-контракт РЕСТАРТ)."""
    body = _bodies()[tool_activity.tool_name]
    arguments = dict(tool_activity.arguments)

    async def restarted():
        return await body(**arguments)
    return restarted
