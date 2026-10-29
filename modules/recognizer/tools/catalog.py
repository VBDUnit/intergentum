# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы каталога (ТЗ 2.3 §2.15; арх модуля §7.0): `list_tools`, `describe_tool`, `list_all_tools`; справочник автора
прав — `reference.py`.

Каталог показывает только доступное вызывающему — той же машиной прав, что проверяет каждый вызов (снимок прав
вызвавшего один раз, сравнение по тулам), поэтому «показали, а вызвать нельзя» невозможно по построению. Сами тулы — под
общими правилами прав, без исключений (вердикт Р16). Недоступный и несуществующий тул в `describe_tool` — одинаково
«нет такого тула»: невидимость, не запрет. `list_all_tools` показывает всю поверхность системы — `only_direct_resolution`.
Внутренние (без внешнего мира), снапшот-контракт — рестарт (чтения), таймаут — 60 с."""
from kernel.tools import ToolArgument
from modules.recognizer import state, texts
from modules.recognizer.rights import machine

CATALOG_TIMEOUT = 60


def caller(ctx):
    return ctx.kernel_get_current_activity_atomic().emitter_id


def accessible(ctx, activity_id):
    aliases = state.SETTINGS.detector.allow_aliases
    return machine.accessible(ctx, machine.snapshot(ctx, activity_id), aliases)


def _group_description(ctx, group, language):
    description = ctx.kernel_get_group_info_atomic(group).description
    if not description:
        return ''
    return description.get(language) or description.get(texts.DEFAULT_LANGUAGE) or ''


async def list_tools(group=None):
    ctx = state.CTX
    tools = accessible(ctx, caller(ctx))
    if group:
        names = sorted(tool.name for tool in tools if tool.group == group)
        if not names:
            return texts.text('catalog.no_group', group=group)
        return '\n'.join([texts.text('catalog.tools', group=group)] + names)
    counts = {}
    for tool in tools:
        if not tool.required and tool.group:
            counts[tool.group] = counts.get(tool.group, 0) + 1   # обязательные и так всегда в контексте
    if not counts:
        return texts.text('catalog.empty')
    language = texts.language()
    lines = [texts.text('catalog.groups')]
    for name in sorted(counts):
        line = texts.text('catalog.group', name=name, count=counts[name])
        description = _group_description(ctx, name, language)
        lines.append(f'{line}: {description}' if description else line)
    return '\n'.join(lines)


async def describe_tool(name):
    ctx = state.CTX
    aliases = state.SETTINGS.detector.allow_aliases
    found = ctx.kernel_find_tool_atomic(name, aliases)
    tool = found[0] if found is not None else None
    if tool is None or not machine.decide(ctx, tool, machine.snapshot(ctx, caller(ctx)), aliases).allowed:
        return texts.text('catalog.no_tool', name=name)
    return '\n'.join(describe_lines(tool, texts.language()))


def describe_lines(tool, language):
    """Строки описания тула: имя, описание, аргументы с пометками (общие у `describe_tool` и справочника)."""
    lines = [tool.name, tool.describe(language)]
    if tool.arguments:
        lines.append(texts.text('catalog.arguments'))
        for argument in tool.arguments:
            marks = [texts.text('catalog.chunks')] if argument.kind == 'chunks' else []
            if argument.optional:
                marks.append(texts.text('catalog.optional'))
            head = f'- {argument.name}' + (f' ({", ".join(marks)})' if marks else '')
            lines.append(f'{head}: {tool.describe_argument(argument.name, language)}')
    return lines


async def list_all_tools(group=None):
    ctx = state.CTX
    allowed = {tool.name for tool in accessible(ctx, caller(ctx))}
    tools = ctx.kernel_get_tools_atomic()
    if group:
        tools = tuple(tool for tool in tools if tool.group == group)
    if not tools:
        return texts.text('catalog.no_group', group=group)
    available, unavailable = texts.text('catalog.available'), texts.text('catalog.unavailable')
    lines = [texts.text('catalog.all')]
    for tool in sorted(tools, key=lambda item: item.name):
        lines.append(f'{tool.name} — {available if tool.name in allowed else unavailable}')
    return '\n'.join(lines)


def _argument(name, ru, en):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=True)


def descriptors():
    """Регистрации тулов каталога (тело и дескриптор рядом; `main.py` только регистрирует)."""
    group_ru, group_en = 'группа тулов; без неё — список групп', 'tool group; without it — the list of groups'
    return (
        (dict(name='list_tools', aliases=('help', 'list_tool_groups'),
              description={'ru': 'Каталог доступных тебе тулов. Без аргумента — группы, в которых у тебя есть тулы; с '
                                 'группой — имена её тулов. Если не помнишь имя тула — спроси здесь, не угадывай.',
                           'en': 'Catalog of the tools available to you. Without an argument — groups where you have '
                                 'tools; with a group — the names of its tools. If you do not remember a tool name, '
                                 'ask here instead of guessing.'},
              arguments=(_argument('group', group_ru, group_en),), default_timeout=CATALOG_TIMEOUT), list_tools),
        (dict(name='describe_tool', aliases=('help_tool',),
              description={'ru': 'Полное описание одного тула: что делает и какие у него аргументы.',
                           'en': 'Full description of one tool: what it does and what arguments it takes.'},
              arguments=(_argument('name', 'имя тула', 'tool name'),), default_timeout=CATALOG_TIMEOUT),
         describe_tool),
        (dict(name='list_all_tools', required=False, meta=(('only_direct_resolution', True),),
              description={'ru': 'Все тулы системы с пометкой, доступен ли каждый тебе. Только по прямому праву.',
                           'en': 'All tools of the system, each marked whether you can use it. Direct right only.'},
              arguments=(_argument('group', 'группа тулов; без неё — все', 'tool group; without it — all'),),
              default_timeout=CATALOG_TIMEOUT), list_all_tools),
    )


BODIES = {'list_tools': list_tools, 'describe_tool': describe_tool, 'list_all_tools': list_all_tools}


def restart_body(tool_activity):
    """Тело воскрешённой из снимка активности каталога — рестарт с аргументами записи (снапшот-контракт РЕСТАРТ)."""
    from modules.recognizer.tools import reference
    body = {**BODIES, **reference.BODIES}[tool_activity.tool_name]
    arguments = dict(tool_activity.arguments)

    async def restarted():
        return await body(**arguments)
    return restarted
