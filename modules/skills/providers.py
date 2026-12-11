# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подстановки навыка: владелец готовит данные одним вызовом, прозу собирает рендерер ядра."""
import dataclasses
import re

from kernel.modules import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
from kernel.render import TEMPLATE_ONLY, TextRenderError
from kernel.rules import RulesEngineError
from modules.skills import grants, state
from modules.skills.shelf import skillfile

PROVIDER = 'get_skill_body'
PREFIX = 'skill.'
GRANTS = 'grants'
GRANTED_TOOLS = 'granted_tools'
REFERENCE = re.compile(r'\{\{\s*(?:#(?:if|iif|each)\s+)?skill\.')


class ProviderError(ValueError):
    """Подстановки навыка не собраны, поэтому права не выдаются."""


def _template(ctx, body):
    if not REFERENCE.search(body):
        return None, ()
    template = ctx.kernel_parse_text_template_non_atomic(body, TEMPLATE_ONLY)
    keys = tuple(name.removeprefix(PREFIX) for name in ctx.kernel_get_template_data_names_non_atomic(template)
                 if name.startswith(PREFIX))
    if GRANTS in keys:
        raise ProviderError('«skill.grants» belongs in the tool-grants block')
    return template, keys


def _check_required_constraints(ctx, tools):
    """Тул указывает, для каких необязательных аргументов поставщик права обязан задать ограничение."""
    for spec in tools:
        found = ctx.kernel_find_tool_atomic(spec['tool'], True)
        if found is None:
            continue
        arguments = spec.get('arguments')
        for name in dict(found[0].meta).get('roles.required_grant_constraints', ()):
            argument = arguments.get(name) if isinstance(arguments, dict) else None
            tree = argument.get('constraint') if isinstance(argument, dict) else None
            if not isinstance(tree, str) or not tree.strip():
                raise ProviderError(f'{spec["tool"]}: missing arguments.{name}.constraint')
            try:
                ctx.kernel_parse_assertion_tree_non_atomic(tree, 'yaml', strict=True)
            except RulesEngineError as error:
                raise ProviderError(f'{spec["tool"]}: invalid arguments.{name}.constraint ({error})') from error


def _prepare_marked(ctx, entry):
    tools = entry.file.tools
    arguments = (spec.get('arguments') for spec in tools)
    marked = any(isinstance(rule, dict) and 'grant' in rule
                 for mapping in arguments if isinstance(mapping, dict) for rule in mapping.values())
    if not marked:
        return entry
    if not ctx.kernel_module_exists_atomic(grants.ROLES):
        return entry  # Права не выдаются без Grant-API, инструкция навыка остаётся доступной.
    functions = ctx.kernel_get_module_public_functions_atomic(grants.ROLES)
    name = 'roles_prepare_rights'
    if not any(item.name == name and item.function_class == FUNCTION_NON_ATOMIC for item in functions):
        raise ProviderError(f'{grants.ROLES}.{name} is unavailable')
    try:
        prepared = ctx.kernel_call_module_function_non_atomic(grants.ROLES, name, tools)
    except ValueError as error:
        raise ProviderError(str(error)) from error
    return dataclasses.replace(entry, file=dataclasses.replace(entry.file, tools=prepared))


def _declaration(ctx, entry, value):
    tools, deny = skillfile.grant_lists(value)
    _check_required_constraints(ctx, tools)
    tools, dropped = skillfile.filter_grants(tools, state.SETTINGS.grant.forbidden)
    if ctx.kernel_module_exists_atomic(grants.ROLES):
        functions = ctx.kernel_get_module_public_functions_atomic(grants.ROLES)
        if any(item.name == grants.CHECK_RIGHTS and item.function_class == FUNCTION_NON_ATOMIC for item in functions):
            problems = ctx.kernel_call_module_function_non_atomic(grants.ROLES, grants.CHECK_RIGHTS, tools, deny)
            if problems:
                raise ProviderError('\n'.join(problems))
    return dataclasses.replace(entry, file=dataclasses.replace(entry.file, tools=tools, deny=deny, dropped=dropped))


def _tool_listing(ctx, tools):
    names = []
    for spec in tools:
        found = ctx.kernel_find_tool_atomic(spec['tool'], True)
        if found is not None and not dict(found[0].meta).get(grants.ONLY_DIRECT):
            names.append(found[0].name)
    return '\n'.join(f'- `{name}`' for name in dict.fromkeys(names)) or 'No tools are granted by this load.'


async def resolve(ctx, entry, body, target_id):
    """Совместно получить от владельца фрагменты прозы и декларацию прав для одной загрузки."""
    try:
        template, prose_keys = _template(ctx, body)
    except TextRenderError as error:
        raise ProviderError(str(error)) from error
    listing = GRANTED_TOOLS in prose_keys
    if listing and not entry.file.dynamic_grants:
        raise ProviderError('«skill.granted_tools» requires a dynamic tool-grants block')
    provider_keys = tuple(key for key in prose_keys if key != GRANTED_TOOLS)
    keys = provider_keys + ((GRANTS,) if entry.file.dynamic_grants else ())
    if not entry.file.dynamic_grants:
        entry = _prepare_marked(ctx, entry)
    if not keys:
        return entry, body, False
    if not ctx.kernel_module_exists_atomic(entry.module):
        raise ProviderError(f'module «{entry.module}» is not loaded')
    functions = ctx.kernel_get_module_public_functions_atomic(entry.module)
    if not any(item.name == PROVIDER and item.function_class == FUNCTION_ASYNC for item in functions):
        raise ProviderError(f'module «{entry.module}» has no async public function «{PROVIDER}»')
    try:
        values = await ctx.kernel_call_module_function_async(entry.module, PROVIDER, entry.name, keys, target_id)
    except Exception as error:
        raise ProviderError(f'«{entry.module}.{PROVIDER}» failed: {error}') from error
    if not isinstance(values, dict):
        raise ProviderError(f'«{entry.module}.{PROVIDER}» must return a mapping')
    for key in keys:
        if key not in values:
            raise ProviderError(f'«{entry.module}.{PROVIDER}» did not return «{key}»')
    for key in provider_keys:
        if not isinstance(values[key], str):
            raise ProviderError(f'«{entry.module}.{PROVIDER}» must return text for «{key}»')
    try:
        if entry.file.dynamic_grants:
            entry = _prepare_marked(ctx, _declaration(ctx, entry, values[GRANTS]))
        if prose_keys:
            data = {PREFIX + key: values[key] for key in provider_keys}
            if listing:
                data[PREFIX + GRANTED_TOOLS] = _tool_listing(ctx, entry.file.tools)
            options = dataclasses.replace(TEMPLATE_ONLY, known_values=data)
            body = await ctx.kernel_render_text_async(template, {}, options)
    except (skillfile.GrantsBlockError, TextRenderError) as error:
        raise ProviderError(str(error)) from error
    return entry, body, True
