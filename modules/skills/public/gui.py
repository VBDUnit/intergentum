# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вклад модуля навыков в GUI — функции договора (арх gui §8; арх навыков §8 «Вклад в интерфейс»; ТЗ 2.7 §6.2–§6.3).

Модуль про фронтенд не знает: файлы `.gui/palettes/skills.toml`, `.gui/activity_settings/skills.toml`,
`.gui/rights/skills.yaml` и функции с фиксированными именами (async, последний аргумент — `context`).

- Палитра «Скиллы»: элементы — все навыки каталога; цели — агенты и нода самой GUI. Бросок действие не делает сам —
  отдаёт вызовы (`calls`), их печатает модуль gui лентой своей GUI-активности, от её имени (права — распознаватель):
  на агента — `load_skill_for_interroom` (навык получает агент, а не GUI-активность — `load_skill` загрузил бы его
  ей самой); на ноду GUI — `create_agent` с ролью `[palette].new_agent_role` (консьерж, решение владельца 29.10) и тот
  же тул на новорождённого (`"$1"`). Повтор — «уже умеет» (`tool_noop`): реакцию «уже умею» фронтенд получает из
  итога цепочки. Право GUI-активности на `load_skill_for_interroom` модуль объявляет в `.gui/rights/skills.yaml`.
- Вкладка «Скиллы» (агентам, только чтение): навыки каталога, которые агент знает, — та же проверка, что умная
  идемпотентность загрузки (`teaching.knows`). Агент в другом процессе — пусто с пояснением."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from modules.skills import state, teaching
from modules.skills.public.api import first_sentence
from modules.skills.shelf import catalog

PALETTE = 'skills'
TAB = 'skills'
LOADED = 'loaded'
LANGUAGES = ('ru', 'en')
TEACH_TOOL = 'load_skill_for_interroom'
CREATE_TOOL = 'create_agent'

TEXTS = {
    'drop_target': {'ru': 'Навык кладут на агента или на ноду GUI.', 'en': 'A skill goes onto an agent or onto the '
                                                                          'GUI node.'},
    'elsewhere': {'ru': 'Агент в другом процессе — что он знает, отсюда не видно.',
                  'en': 'The agent is in another process — what it knows is not visible from here.'},
    'readonly': {'ru': 'Только чтение: навыку учат броском из палитры «Скиллы».',
                 'en': 'Read only: teach a skill by dropping it from the «Skills» palette.'},
    'refused': {'ru': 'Только чтение: навыки необратимы до смены роли.',
                'en': 'Read only: skills cannot be taken back until the role changes.'},
}


def _text(key, context):
    texts = TEXTS[key]
    return texts.get((context or {}).get('language')) or texts['en']


def _id(value):
    try:
        return Identifier.parse(value if isinstance(value, str) else value.value)
    except (IdentifierError, AttributeError):
        return None


def _same(activity, text):
    """GUI отдаёт кандидатов объектами-идентификаторами ядра, а свою ноду в `context['gui']` — строкой (v26.114)."""
    return text is not None and str(activity) == str(text)


# --- палитра ---

async def gui_palette_items(palette, context):
    if palette != PALETTE:
        return []
    entries = (state.CATALOG or catalog.EMPTY).skills
    return [{'id': entry.name, 'title': {language: entry.name for language in LANGUAGES},
             'text': {language: entry.description for language in LANGUAGES}} for entry in entries]


async def gui_palette_targets(palette, item, candidates, context):
    """Цели — агенты (по виду id: нода может быть в другом мире) и нода самой GUI. Быстро: без похода по лентам."""
    gui = (context or {}).get('gui')
    return {'allow': [candidate for candidate in candidates
                      if _same(candidate, gui) or isinstance(_id(candidate), AgentActivityId)]}


async def gui_palette_drop(palette, item, activity, context):
    if _same(activity, (context or {}).get('gui')):
        return {'calls': [{'tool': CREATE_TOOL, 'args': {'role': state.SETTINGS.palette.new_agent_role}},
                          {'tool': TEACH_TOOL, 'args': {'activity_id': '$1', 'skill': item}}]}
    if isinstance(_id(activity), AgentActivityId):
        return {'calls': [{'tool': TEACH_TOOL, 'args': {'activity_id': str(activity), 'skill': item}}]}
    return {'error': _text('drop_target', context)}


# --- вкладка «Скиллы» ---

async def gui_activity_settings_get(activity_id, tab, context):
    if tab != TAB:
        return {}
    ctx = state.CTX
    agent_id = _id(activity_id)
    agent = ctx.kernel_find_activity_atomic(agent_id) if agent_id is not None else None
    if not isinstance(agent, AgentActivity):
        return {LOADED: {'value': [], 'readonly': True, 'note': _text('elsewhere', context)}}
    rows = []
    for entry in (state.CATALOG or catalog.EMPTY).skills:
        if await teaching.knows(ctx, entry, agent):
            rows.append({'id': entry.name, 'name': entry.name, 'description': first_sentence(entry.description),
                         'module': entry.module, 'readonly': True})
    return {LOADED: {'value': rows, 'readonly': True, 'note': _text('readonly', context)}}


async def gui_activity_setting_get(activity_id, tab, key, context):
    """Одно поле вкладки — из общего ответа."""
    return (await gui_activity_settings_get(activity_id, tab, context)).get(key)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    """Вкладка — только чтение (навыки необратимы до смены роли): на каждый ключ правки и сброса — честный отказ."""
    if tab != TAB:
        return {}
    return {path: _text('refused', context) for path in list(changes or {}) + list(reset or ())}


FUNCTIONS = (
    ('gui_palette_items', gui_palette_items, 'договор с модулем GUI (арх gui §8): элементы палитры «Скиллы»'),
    ('gui_palette_targets', gui_palette_targets, 'договор с модулем GUI: на кого можно положить навык'),
    ('gui_palette_drop', gui_palette_drop, 'договор с модулем GUI: вызовы тулов броска навыка'),
    ('gui_activity_settings_get', gui_activity_settings_get, 'договор с модулем GUI: вкладка «Скиллы» агента'),
    ('gui_activity_setting_get', gui_activity_setting_get, 'договор с модулем GUI: одно поле вкладки «Скиллы»'),
    ('gui_activity_settings_set', gui_activity_settings_set,
     'договор с модулем GUI: правка вкладки «Скиллы» — только чтение, отказ на каждый ключ'),
)
