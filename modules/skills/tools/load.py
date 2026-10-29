# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы загрузки навыка (ТЗ 2.7 §1.3–§1.5; арх модуля §7): `load_skill`, `load_skill_for`.

`load_skill(skill_name)` — методичка ответом в слот агента (эмиттера своей активности) и права навыка ему же. Какие
навыки агенту можно — решает право роли на этот тул с ограничением `skill_name`: распознаватель проверил аргумент до
тела. `load_skill_for(activity_id, skill)` — то же для другой активности своей комнаты: методичка — сообщением в её
ленту с метой `skill_name`, повтор — «уже умеет» с `tool_noop=true`.

Методичка — тело `SKILL.md` с развёрнутыми включениями (`@путь`, `# Read before путь`) дверью ядра, только из папки
навыка (`IncludeOptions.root`): включение наружу (`..`, абсолютный путь, `@~/`, ссылка) не читается — маркер, строка в
ответе, WARNING `skills.include_outside`. Права даёт только блок `tool-grants` самого `SKILL.md`. Метка `import`
(«агент получил информацию снаружи») — на ответе, только если навык не с полки модуля (сейчас таких полок нет)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import Identifier, IdentifierError
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.includes import IncludeError, IncludeLimitError, IncludeOptions, IncludeOutsideRootError
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.skills import grants, state, texts
from modules.skills.shelf import catalog

MODULE = 'skills'
SKILL_KEY = grants.SKILL_MARKER
NOOP_KEY = 'tool_noop'
IMPORT_KEY = 'import'
IMPORT_MARK = 'filesystem'
INCLUDE_OUTSIDE = 'skills.include_outside'
#: Таймаут жизни по умолчанию (оператор переопределяет `[tool_timeouts]`): развёртка включений и Grant-API — секунды.
TIMEOUT = 600


async def _instruction(ctx, entry):
    """Методичка с развёрнутыми включениями из папки навыка → `(текст, строки ответа)`."""
    strict = IncludeOptions(root=entry.folder)
    try:
        return await ctx.kernel_expand_includes_async(entry.file.instruction, entry.folder, strict), []
    except IncludeOutsideRootError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, INCLUDE_OUTSIDE, f'навык {entry.name}: {error}')
        lines = [texts.text('include_outside', reason=error)]
    except IncludeLimitError as error:
        return entry.file.instruction, [texts.text('include_failed', reason=error)]
    except IncludeError as error:                        # нет файла, цикл: маркер на месте директивы
        lines = [texts.text('include_failed', reason=error)]
    lenient = IncludeOptions(root=entry.folder, on_missing='marker', on_cycle='marker')
    try:
        return await ctx.kernel_expand_includes_async(entry.file.instruction, entry.folder, lenient), lines
    except IncludeError as error:
        return entry.file.instruction, lines + [texts.text('include_failed', reason=error)]


async def teach(ctx, entry, target_id):
    """Методичка и права навыка цели → `(текст ответа целиком)`."""
    instruction, lines = await _instruction(ctx, entry)
    lines += await grants.Granting(ctx, entry, target_id).grant()
    head = [texts.text('loaded', name=entry.name, folder=entry.folder)] + lines
    return '\n'.join(head) + '\n\n' + instruction


def _message(author, text, entry, *, mark_skill=False):
    message = Message((TextChunk(text),), author=author)
    if entry.kind != catalog.KIND_MODULE:
        message.meta.set(AREA_GLOBAL, IMPORT_KEY, IMPORT_MARK)
    if mark_skill:
        message.meta.set(AREA_GLOBAL, SKILL_KEY, entry.name)
    return message


async def load_skill(skill_name):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    entry = (state.CATALOG or catalog.EMPTY).find(skill_name)
    if entry is None:
        return texts.text('no_skill', name=skill_name)
    return _message(me.id, await teach(ctx, entry, me.emitter_id), entry)


def _knows(activity, name):
    feed = activity.feed
    for index in range(feed.length_atomic()):
        found, value = feed.get_message_at_atomic(index).meta.try_get(AREA_GLOBAL, SKILL_KEY)
        if found and value == name:
            return True
    return False


def _answer(me, text, *, noop=False):
    """Ответ тула — последним сообщением своей ленты; `noop` — «ничего не сделано — уже было» (`tool_noop=true`)."""
    message = Message((TextChunk(text),), author=me.id)
    if noop:
        message.meta.set(AREA_GLOBAL, NOOP_KEY, True)
    me.feed.add_message_atomic(message)
    return None


async def load_skill_for(activity_id, skill):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    entry = (state.CATALOG or catalog.EMPTY).find(skill)
    if entry is None:
        return texts.text('no_skill', name=skill)
    try:
        target_id = Identifier.parse(activity_id)
    except IdentifierError:
        return texts.text('refused_target', target=activity_id)
    target = ctx.kernel_find_activity_atomic(target_id)
    if target is None:
        return texts.text('refused_target', target=activity_id)
    if target.room_id != me.room_id:
        return texts.text('refused_outside', target=activity_id)
    if _knows(target, entry.name):
        return _answer(me, texts.text('already_knows', target=activity_id, name=entry.name), noop=True)
    text = await teach(ctx, entry, target_id)
    ctx.kernel_add_message_atomic(target_id, _message(me.id, text, entry, mark_skill=True))
    return _answer(me, texts.text('taught', name=entry.name, target=activity_id))


def _argument(name, en, ru):
    return ToolArgument(name, 'text', {'en': en, 'ru': ru})


LOAD_SKILL = dict(
    name='load_skill',
    description={'en': 'Load a skill: you get its instructions and the tools it needs. Load a skill when your task '
                       'matches its description. Skills you can load:\n{{#lod}}{{skill_announces}}{{#or}}'
                       '{{skill_announces_short}}{{#or}}{{skill_names}}{{/lod}}',
                 'ru': 'Загрузить навык: получишь его инструкцию и нужные ему тулы. Загружай навык, когда задача '
                       'подходит под его описание. Навыки, которые можно загрузить:\n{{#lod}}{{skill_announces}}'
                       '{{#or}}{{skill_announces_short}}{{#or}}{{skill_names}}{{/lod}}'},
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

TOOLS = ((LOAD_SKILL, load_skill), (LOAD_SKILL_FOR, load_skill_for))
