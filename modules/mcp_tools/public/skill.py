# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две проекции принятых настроек и снимков регистрации: каталог формы и декларация навыка."""
from kernel.modules import FUNCTION_ASYNC
from kernel.rules.errors import RulesEngineError
from modules.mcp_tools import skill_defaults, state, texts
from modules.mcp_tools.schema import AUTO_CONSTRAINT, server_limits, settings_key, tool_limits

SKILL = 'mcp'
SOURCE = 'mcp_servers'


def _registered_info(ctx, avatar):
    if avatar is None or state.MANAGER.avatar(avatar.name) is not avatar:
        return None
    found = ctx.kernel_find_tool_atomic(avatar.name)
    if found is None:
        return None
    info, _alias = found
    meta = dict(info.meta)
    if (info.owner == avatar.info.owner and info.arguments == avatar.info.arguments
            and meta.get('mcp.config') == avatar.plan.server and meta.get('mcp.tool') == avatar.plan.mcp_name):
        return info
    return None


def _arguments(ctx, settings, avatar):
    rows, rules = [], {}
    valid = True
    for argument in avatar.info.arguments:
        original = avatar.property_of(argument.name)
        key = settings_key(avatar.plan.server, avatar.plan.mcp_name, original)
        entry = settings.skill_arguments.get(key)
        constraint = entry.constraint if entry is not None else AUTO_CONSTRAINT
        if constraint.strip() == AUTO_CONSTRAINT:
            constraint = skill_defaults.constraint_for(avatar, argument.name)
        status = None
        if constraint.strip():
            try:
                ctx.kernel_parse_assertion_tree_non_atomic(constraint, 'yaml', strict=True)
            except RulesEngineError as error:
                status = texts.both('skill_bad_constraint', reason=str(error))
            else:
                rules[argument.name] = {'constraint': constraint}
        elif not argument.optional:
            status = texts.both('skill_missing_constraint')
        valid = valid and status is None
        original_name = f' ({original})' if original != argument.name else ''
        rows.append(dict(id=key, title=argument.name + original_name, description=argument.description,
                         note=None if argument.optional else texts.both('skill_required'), status=status))
    return rows, rules if valid else None


def _snapshot():
    manager = state.MANAGER
    settings = manager.settings
    for name in manager.order:
        record = manager.record(name)
        if record is None:
            continue
        entry = settings.servers.get(name)
        enabled = not record.config.disabled and (entry is None or entry.enabled)
        connection = record.connection
        rows = record.skill_tools if enabled and connection is not None and connection.alive() else None
        yield settings, name, record.config_disabled, entry is None or entry.include_in_skill, rows


def _tool(ctx, settings, server, descriptor, avatar, bad_schema):
    key = settings_key(server, descriptor.name)
    preference = settings.skill_tools.get(key)
    included = preference is None or preference.included
    title = descriptor.name
    args, rules, status = [], None, None
    info = _registered_info(ctx, avatar)
    if info is not None:
        if avatar.name != title:
            title = f'{avatar.name} ({title})'
        args, rules = _arguments(ctx, settings, avatar)
        if rules is None:
            status = texts.both('skill_tool_constraints')
    else:
        status = texts.both('skill_bad_schema' if bad_schema else 'skill_not_registered')
    description = descriptor.description or texts.both('tool_description', tool=descriptor.name, server=server)
    row = dict(id=key, title=title, description=description, status=status,
               children={'skill_arguments': {'rows': args}})
    if info is not None:
        _, output = tool_limits(settings, server, descriptor.name)
        row['note'] = texts.both('effective_limits', timeout=info.effective_timeout, output=output)
    return row, dict(tool=avatar.name, arguments=rules) if included and rules is not None else None


async def get_settings_catalog(source):
    if source != SOURCE:
        raise ValueError(f'unknown settings catalog {source!r}')
    ctx = state.CTX
    servers = {}
    for settings, server, disabled_in_config, _include, records in _snapshot():
        rows = [_tool(ctx, settings, server, *record)[0] for record in records or ()]
        status = texts.both('skill_list_unavailable') if records is None else None
        timeout, output = server_limits(settings, server)
        servers[server] = dict(hidden=disabled_in_config, note=texts.both('effective_limits', timeout=timeout, output=output),
                               children={'skill_tools': dict(rows=rows, status=status)})
    return servers


async def get_skill_body(name, keys, recipient):
    if name != SKILL:
        raise ValueError(f'unknown skill {name!r}')
    ctx = state.CTX
    tools = []
    for settings, server, _disabled_in_config, include, records in _snapshot():
        if include:
            for record in records or ():
                _, grant = _tool(ctx, settings, server, *record)
                if grant is not None:
                    tools.append(grant)
    values = {'grants': {'tools': tools}}
    return {key: values[key] for key in keys}


FUNCTIONS = (
    ('get_settings_catalog', get_settings_catalog, FUNCTION_ASYNC,
     'Вернуть данные каталога формы настроек по имени источника.'),
    ('get_skill_body', get_skill_body, FUNCTION_ASYNC, 'Подготовить прозу и декларацию прав динамического навыка.'),
)
