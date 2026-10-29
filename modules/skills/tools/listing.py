# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `list_skills` (ТЗ 2.7 §1.6; арх модуля §7): навыки, которые вызывающий может загрузить сам, таблицей.

Отбор — пробная проверка вызова `load_skill` распознавателем (публичная функция по обязательной процедуре):
недоступное не показывается — невидимость, не запрет. Распознавателя нет — все навыки. Каталог — из памяти."""
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.tools import ToolArgument
from modules.skills import grants, state, texts
from modules.skills.shelf import catalog

ALL = 'all'
TIMEOUT = 600


def allowed(ctx, activity_id, entries):
    """Навыки, загрузку которых активности пропустит распознаватель; его нет — все; не проверено — показываем."""
    if grants._functions(ctx, grants.RECOGNIZER).get(grants.CHECK_CALL) != FUNCTION_NON_ATOMIC:
        return entries
    out = []
    for entry in entries:
        verdict = ctx.kernel_call_module_function_non_atomic(grants.RECOGNIZER, grants.CHECK_CALL, activity_id,
                                                             grants.LOAD_SKILL, {'skill_name': entry.name})
        if not verdict.get('checked') or verdict.get('allowed'):
            out.append(entry)
    return out


def _cell(text):
    return ' '.join(str(text).split()).replace('|', '\\|')


async def list_skills(source=None, context=None):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    entries = (state.CATALOG or catalog.EMPTY).skills
    if source and source.strip().casefold() != ALL:
        entries = [entry for entry in entries if entry.module.casefold() == source.strip().casefold()]
    entries = allowed(ctx, me.emitter_id, entries)
    if not entries:
        return texts.text('list_empty')
    rows = [texts.text('list_row', name=entry.name, description=_cell(entry.description), module=entry.module,
                       folder=entry.folder) for entry in entries]
    return '\n'.join([texts.text('list_header')] + rows)


LIST_SKILLS = dict(
    name='list_skills',
    description={'en': 'List the skills you can load: name, description, module and folder.',
                 'ru': 'Список навыков, которые можно загрузить: имя, описание, модуль и папка.'},
    arguments=(ToolArgument('source', 'text', {'en': 'a module name or «all» (default)',
                                               'ru': 'имя модуля или «all» (по умолчанию)'}, optional=True),
               ToolArgument('context', 'text', {'en': 'why you ask', 'ru': 'зачем спрашиваешь'}, optional=True)),
    group='diagnostics', external=False, required=False, default_timeout=TIMEOUT)

TOOLS = ((LIST_SKILLS, list_skills),)
