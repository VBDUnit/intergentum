# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вклад модуля ролей в GUI — функции договора (арх gui §8, канон v26.69; ТЗ 2.5 §2.13; письма сессии GUI 22.10).

Модуль про фронтенд не знает: файлы `.gui/palettes/roles.toml` и `.gui/activity_settings/rights.toml` и функции с
фиксированными именами (async, последний аргумент — `context`, тексты ответов — на языке окна `context["language"]`).
Действия над агентами функции не делают: отдают вызовы тулов (`calls`), их печатает модуль gui лентой своей
GUI-активности — права проверяет распознаватель, как у любого действия человека. Вызовы — межкомнатными тулами: человек
работает с агентом любой комнаты, а активность бекенда GUI лежит в своей (решение архитектора 22.10).

- Палитра «Роли»: элементы — роли поиска; цели — агенты и нода самой GUI; бросок на агента — `assign_role_interroom`,
  на ноду GUI — `create_agent` с этой ролью; повтор той же роли — ответ тула с `tool_noop`.
- Вкладка «Права» (агентам): роль — выбором (`calls`: `assign_role_interroom`, «вернуть» — `revoke_role_interroom`);
  права ленты — только чтение (выдача и отзыв отдельного права — TODO §2.14 ТЗ: дыра «выдающий не проверяется»).
  Разбор права — зона распознавателя: `recognizer_parse_right` по процедуре 060; нет функции — строк нет, с пояснением.

- Меню агента (`.gui/activity_menu/rights.toml`; решение владельца 30.10): «Заблокировать все права» — тулом
  `block_tools_interroom` от имени человека (`action.run_tool_async`); заблокирован (по ленте агента, `block.py`) —
  вместо пункта дерево с «Снять блокировку прав» (`unblock_tools_interroom`). Агент в другом процессе — состояния
  отсюда не видно: пункт «Заблокировать» (повтор безвреден, ответ — `tool_noop`).

Публичного события «набор ролей изменился» нет: роли — файлы, слежения за ними нет (поиск на каждый вызов)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from kernel.modules import FUNCTION_NON_ATOMIC
from modules.roles import block, catalog, install, state

PALETTE = 'roles'
TAB = 'rights'
RECOGNIZER = 'recognizer'
PARSE_RIGHT = 'recognizer_parse_right'
ROLE_NAME = 'role.name'
ROLE_PATH = 'role.path'
GRANTS = 'grants'

TEXTS = {
    'menu_unknown': {'ru': 'Неизвестный пункт меню.', 'en': 'Unknown menu item.'},
    'drop_target': {'ru': 'Роль кладут на агента или на ноду GUI.', 'en': 'A role goes onto an agent or onto the GUI node.'},
    'readonly': {'ru': 'Только чтение.', 'en': 'Read only.'},
    'grants_later': {'ru': 'Выдача и отзыв прав из интерфейса — позже; права даёт роль.',
                     'en': 'Granting and revoking rights from the interface comes later; rights come with the role.'},
    'no_recognizer': {'ru': 'Нет модуля распознавания вызовов тулов — права не разобрать.',
                      'en': 'There is no tool call recognizer module — the rights cannot be read.'},
    'elsewhere': {'ru': 'Агент в другом процессе — роль меняется броском палитры.',
                  'en': 'The agent is in another process — change its role by dropping from the palette.'},
    'from_role': {'ru': 'от роли {role}', 'en': 'from the role {role}'},
    'not_from_role': {'ru': 'выдано не ролью', 'en': 'granted not by a role'},
}


def _text(key, context, **values):
    texts = TEXTS[key]
    text = texts.get((context or {}).get('language')) or texts['en']
    for name, value in values.items():
        text = text.replace('{' + name + '}', str(value))
    return text


def _id(text):
    try:
        return Identifier.parse(text if isinstance(text, str) else text.value)
    except (IdentifierError, AttributeError):
        return None


# --- палитра ---

async def gui_palette_items(palette, context):
    if palette != PALETTE:
        return []
    found = await catalog.scan_async(state.CTX, True)
    return [{'id': entry.address, 'title': dict(entry.titles), 'text': dict(entry.description)} for entry in found.roles]


def _same(activity, text):
    """Тот же ли id: GUI отдаёт кандидатов объектами-идентификаторами ядра, а свою ноду в `context['gui']` — строкой
    (письмо сессии ролей 27.10) — сравнение по тексту id."""
    return text is not None and str(activity) == str(text)


async def gui_palette_targets(palette, item, candidates, context):
    """Цели — агенты (по виду id: нода может быть в другом мире) и нода самой GUI. Быстро: без похода по лентам."""
    gui = (context or {}).get('gui')
    return {'allow': [candidate for candidate in candidates
                      if _same(candidate, gui) or isinstance(_id(candidate), AgentActivityId)]}


async def gui_palette_drop(palette, item, activity, context):
    if _same(activity, (context or {}).get('gui')):
        return {'calls': [{'tool': 'create_agent', 'args': {'role': item}}]}
    if isinstance(_id(activity), AgentActivityId):
        return {'calls': [{'tool': 'assign_role_interroom',
                           'args': {'target_activity_id': str(activity), 'role': item}}]}
    return {'error': _text('drop_target', context)}


# --- вкладка «Права» ---

def _parser():
    """Функция разбора права у распознавателя по процедуре 060 или `None`."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(RECOGNIZER):
        return None
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)}
    function = functions.get(PARSE_RIGHT)
    return function if function is not None and function.function_class == FUNCTION_NON_ATOMIC else None


def _grants(agent_id, context):
    ctx = state.CTX
    if _parser() is None:
        return {'value': [], 'readonly': True, 'note': _text('no_recognizer', context)}
    rows = []
    for message_id, message in ctx.kernel_find_messages_atomic(agent_id, 'type', 'tool', False):
        parsed = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, PARSE_RIGHT, message)
        if parsed is None:
            continue
        found, role = message.meta.find_visible(install.KEY_NAME)
        rows.append({'id': message_id.value, 'tool': parsed['tool'], 'deny': parsed['deny'],
                     'strength': 'weak' if parsed['extended'] else 'strong', 'arguments': sorted(parsed['arguments']),
                     'source': 'role' if found else 'other', 'readonly': True,
                     'note': _text('from_role', context, role=role) if found else _text('not_from_role', context)})
    return {'value': rows, 'readonly': True, 'note': _text('grants_later', context)}


async def gui_activity_settings_get(activity_id, tab, context):
    if tab != TAB:
        return {}
    ctx = state.CTX
    agent_id = _id(activity_id)
    agent = ctx.kernel_find_activity_atomic(agent_id) if agent_id is not None else None
    language = (context or {}).get('language')
    found = await catalog.scan_async(ctx, True)
    options = [{'value': entry.address, 'label': entry.titles.get(language) or entry.titles['en']}
               for entry in found.roles]
    if not isinstance(agent, AgentActivity):
        note = _text('elsewhere', context)
        return {ROLE_NAME: {'value': '', 'readonly': True, 'note': note},
                ROLE_PATH: {'value': '', 'readonly': True, 'note': note},
                GRANTS: {'value': [], 'readonly': True, 'note': note}}
    current = install.identify(ctx, agent.id) or ('', '')
    return {ROLE_NAME: {'value': current[0], 'options': options},
            ROLE_PATH: {'value': current[1], 'readonly': True},
            GRANTS: _grants(agent.id, context)}


async def gui_activity_setting_get(activity_id, tab, key, context):
    values = await gui_activity_settings_get(activity_id, tab, context)
    return values.get(key)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    """Роль — вызовами тулов (`calls` с `key`); прочее — «только чтение» у своего пути."""
    if tab != TAB:
        return {}
    results, calls = {}, []
    target = activity_id if isinstance(activity_id, str) else activity_id.value
    for path, value in (changes or {}).items():
        if path == ROLE_NAME and value:
            calls.append({'tool': 'assign_role_interroom', 'key': ROLE_NAME,
                          'args': {'target_activity_id': target, 'role': value}})
        elif path == ROLE_NAME:
            calls.append({'tool': 'revoke_role_interroom', 'key': ROLE_NAME, 'args': {'target_activity_id': target}})
        else:
            results[path] = _text('readonly', context)
    for path in reset or ():
        if path == ROLE_NAME:
            calls.append({'tool': 'revoke_role_interroom', 'key': ROLE_NAME, 'args': {'target_activity_id': target}})
        else:
            results[path] = _text('readonly', context)
    return {'results': results, 'calls': calls}


MENU_BLOCK = 'block'
MENU_UNBLOCK = 'unblock'
UNBLOCK_ITEM = {'id': MENU_UNBLOCK, 'kind': 'item', 'for': ['agent'],
                'title': {'ru': 'Снять блокировку прав', 'en': 'Take off the rights block'},
                'help': {'ru': 'Агент снова может вызывать тулы по своим правам.',
                         'en': 'The agent can call tools by its rights again.'}}
MENU_TOOLS = {MENU_BLOCK: 'block_tools_interroom', MENU_UNBLOCK: 'unblock_tools_interroom'}


async def gui_activity_menu_state(activity_id, items, context):
    """Быстро, без внешнего мира: агент этого мира заблокирован — дерево с «Снять блокировку»; иначе — «Заблокировать»
    (только агентам; агент в другом процессе — тоже «Заблокировать»)."""
    agent_id = _id(activity_id)
    agent_id = agent_id if isinstance(agent_id, AgentActivityId) else None
    found = state.CTX.kernel_find_activity_atomic(agent_id) if agent_id is not None else None
    agent = agent_id is not None and (found is None or isinstance(found, AgentActivity))
    if agent and found is not None and block.is_blocked(state.CTX, agent_id):
        return {'tree': [UNBLOCK_ITEM]}
    return {'items': {item: {'visible': agent, 'enabled': agent, 'note': None} for item in items if item == MENU_BLOCK}}


async def gui_activity_menu_click(activity_id, item, context, *, action=None):
    """Нажатие — тулом от имени человека; ответ — `None` или текст отказа на языке окна."""
    tool = MENU_TOOLS.get(item)
    if tool is None:
        return _text('menu_unknown', context)
    target = activity_id if isinstance(activity_id, str) else activity_id.value
    outcome = await action.run_tool_async(tool, {'target_activity_id': target})
    return None if outcome['status'] in ('done', 'already') else (outcome.get('text') or outcome.get('reason'))


FUNCTIONS = tuple((function.__name__, function) for function in (
    gui_palette_items, gui_palette_targets, gui_palette_drop, gui_activity_settings_get, gui_activity_setting_get,
    gui_activity_settings_set, gui_activity_menu_state, gui_activity_menu_click))
