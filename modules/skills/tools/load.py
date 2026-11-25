# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы загрузки навыка (ТЗ 2.7 §1.3–§1.5, §6.1; арх модуля §7): `load_skill`, `load_skill_for`,
`load_skill_for_interroom`.

Все три — над одной функцией «загрузить навык в активность» (`teaching.prepare`: умная идемпотентность, методичка,
права навыка через Grant-API ролей); различаются только целью и тем, куда идёт методичка:
- `load_skill(skill_name)` — цель — сам вызывающий (эмиттер своей активности), методичка — ответом ему; какие навыки
  можно, решает право роли на этот тул с ограничением `skill_name` (распознаватель проверил аргумент до тела);
- `load_skill_for(activity_id, skill)` — агент своей комнаты: методичка — сообщением в его ленту с метой `skill_name`;
- `load_skill_for_interroom(activity_id, skill)` — агент любой комнаты: в этом мире — как выше, нет его здесь — запрос
  `skills.teach` мирам дерева (`handlers/requests.py` учит своим агентом той же функцией). Только прямым правом: им
  бросок палитры учит агента от имени GUI-активности.

Навык у цели уже есть — ответ «уже умеет» с `tool_noop=true`, ничего не печатается. Метка `import` («агент получил
информацию снаружи») — на методичке, только если навык не с полки модуля (сейчас таких полок нет)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.channels import RequestError
from kernel.tools import ToolArgument
from modules.skills import grants, state, teaching, texts
from modules.skills.shelf import catalog

MODULE = 'skills'
SKILL_KEY = grants.SKILL_MARKER
NOOP_KEY = 'tool_noop'
IMPORT_KEY = 'import'
IMPORT_MARK = 'filesystem'
#: Вид запроса дальней ветки `load_skill_for_interroom` — обработчик в каждом мире (`handlers/requests.py`).
TEACH_KIND = 'skills.teach'
#: Таймаут жизни по умолчанию (оператор переопределяет `[tool_timeouts]`): развёртка включений и Grant-API — секунды.
TIMEOUT = 600


def _message(author, chunks, entry, *, mark_skill=False):
    message = Message(tuple(TextChunk(text) for text in chunks), author=author)
    if entry.kind != catalog.KIND_MODULE:
        message.meta.set(AREA_GLOBAL, IMPORT_KEY, IMPORT_MARK)
    if mark_skill:
        message.meta.set(AREA_GLOBAL, SKILL_KEY, entry.name)
    return message


def _answer(me, text, *, noop=False):
    """Ответ тула — последним сообщением своей ленты; `noop` — «ничего не сделано — уже было» (`tool_noop=true`)."""
    message = Message((TextChunk(text),), author=me.id)
    if noop:
        message.meta.set(AREA_GLOBAL, NOOP_KEY, True)
    me.feed.add_message_atomic(message)
    return None


async def load_skill(skill_name):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    entry = (state.CATALOG or catalog.EMPTY).find(skill_name)
    if entry is None:
        return texts.text('no_skill', name=skill_name)
    prepared = await teaching.prepare(ctx, entry, me.emitter_id)
    if prepared.error:
        return prepared.error
    if prepared.noop:
        return _answer(me, texts.text('already_loaded', name=entry.name), noop=True)
    if prepared.report:
        return _answer(me, prepared.report)
    return _message(me.id, prepared.chunks, entry, mark_skill=prepared.dynamic)


async def teach_into(ctx, entry, target_id, author_id):
    """Научить агента этого мира и вернуть исход для ответа вызывающему."""
    prepared = await teaching.prepare(ctx, entry, target_id)
    if prepared.chunks:
        ctx.kernel_add_message_atomic(target_id, _message(author_id, prepared.chunks, entry, mark_skill=True))
    return prepared


def _target(activity_id):
    """Текст id → id агента или `None`."""
    try:
        target_id = Identifier.parse(activity_id)
    except IdentifierError:
        return None
    return target_id if isinstance(target_id, AgentActivityId) else None


async def _far(me, entry, target_id):
    """Дальняя ветка межкомнатного: запрос мирам дерева; ответ мира, где цель нашлась, — ответ тула."""
    ctx = state.CTX
    seconds = state.SETTINGS.interroom.reply_timeout_sec
    try:
        outcome = await ctx.kernel_request_module_async(TEACH_KIND, {'target': target_id.value, 'skill': entry.name,
                                                                     'author': me.id.value},
                                                        scope='tree', deadline=seconds)
    except RequestError as error:
        return texts.text('refused_request', reason=error)
    for reply in outcome.replies.values():
        if not isinstance(reply, dict) or not reply.get('found'):
            continue
        if reply.get('error'):
            return texts.text('refused_far', target=target_id.value, reason=reply['error'])
        if reply.get('noop'):
            return _answer(me, texts.text('already_knows', target=target_id.value, name=entry.name), noop=True)
        if isinstance(reply.get('report'), str):
            return _answer(me, reply['report'])
        return _answer(me, texts.text('taught', name=entry.name, target=target_id.value))
    silent = [str(source) for source in outcome.missing] + ([f'+{outcome.pending}'] if outcome.pending else [])
    if silent:
        return texts.text('refused_silent', target=target_id.value, seconds=seconds, silent=', '.join(silent))
    return texts.text('refused_target', target=target_id.value)


async def _teach_for(activity_id, skill, *, interroom):
    """Общее тело `load_skill_for` и `load_skill_for_interroom`: цель — агент; своя комната или (межкомнатный)
    любая комната этого мира, а нет её в этом мире — дальняя ветка."""
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    entry = (state.CATALOG or catalog.EMPTY).find(skill)
    if entry is None:
        return texts.text('no_skill', name=skill)
    target_id = _target(activity_id)
    if target_id is None:
        return texts.text('refused_not_agent', target=activity_id)
    target = ctx.kernel_find_activity_atomic(target_id)
    if target is None:
        return await _far(me, entry, target_id) if interroom else texts.text('refused_target', target=activity_id)
    if not isinstance(target, AgentActivity):
        return texts.text('refused_not_agent', target=activity_id)
    if not interroom and target.room_id != me.room_id:
        return texts.text('refused_outside', target=activity_id)
    prepared = await teach_into(ctx, entry, target_id, me.id)
    if prepared.error:
        return prepared.error
    if prepared.noop:
        return _answer(me, texts.text('already_knows', target=activity_id, name=entry.name), noop=True)
    if prepared.report:
        return _answer(me, prepared.report)
    return _answer(me, texts.text('taught', name=entry.name, target=activity_id))


async def load_skill_for(activity_id, skill):
    return await _teach_for(activity_id, skill, interroom=False)


async def load_skill_for_interroom(activity_id, skill):
    return await _teach_for(activity_id, skill, interroom=True)


def _argument(name, en, ru):
    return ToolArgument(name, 'text', {'en': en, 'ru': ru})


LOAD_SKILL = dict(
    name='load_skill',
    # Рендерер сравнивает длины веток до подстановок, поэтому у каждого уровня своя подпись списка.
    description={'en': 'Load a skill when your task matches its description to get its instructions and tools.\n'
                       '{{#lod}}Skills you can load, with their purpose and when to use them:\n{{skill_announces}}'
                       '{{#or}}Skills and their purpose:\n{{skill_announces_short}}'
                       '{{#or}}Skills: {{skill_names}}{{/lod}}',
                 'ru': 'Загрузи навык, если он подходит задаче, чтобы получить инструкцию и нужные тулы.\n'
                       '{{#lod}}Доступные навыки, их назначение и случаи применения:\n{{skill_announces}}'
                       '{{#or}}Навыки и их назначение:\n{{skill_announces_short}}'
                       '{{#or}}Навыки: {{skill_names}}{{/lod}}'},
    arguments=(_argument('skill_name', 'the name of the skill', 'имя навыка'),),
    external=True, required=True, default_timeout=TIMEOUT)

LOAD_SKILL_FOR = dict(
    name='load_skill_for',
    description={'en': 'Teach a skill to another activity of your room: its instructions and the tools it needs go '
                       'to that activity.',
                 'ru': 'Научить навыку другую активность своей комнаты: инструкция и нужные навыку тулы уходят ей.'},
    arguments=(_argument('activity_id', 'the id of the activity to teach', 'id активности, которую учить'),
               _argument('skill', 'the name of the skill', 'имя навыка')),
    external=True, required=False, default_timeout=TIMEOUT)

LOAD_SKILL_FOR_INTERROOM = dict(
    name='load_skill_for_interroom',
    description={'en': 'Teach a skill to an agent of any room of any world: its instructions and the tools it needs '
                       'go to that agent. Direct right only.',
                 'ru': 'Научить навыку агента любой комнаты любого мира: инструкция и нужные навыку тулы уходят ему. '
                       'Только по прямому праву.'},
    arguments=(_argument('activity_id', 'the id of the agent to teach', 'id агента, которого учить'),
               _argument('skill', 'the name of the skill', 'имя навыка')),
    external=True, required=False, meta=(('only_direct_resolution', True),), default_timeout=TIMEOUT)

TOOLS = ((LOAD_SKILL, load_skill), (LOAD_SKILL_FOR, load_skill_for),
         (LOAD_SKILL_FOR_INTERROOM, load_skill_for_interroom))
