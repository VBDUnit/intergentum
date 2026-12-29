# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Справочник автора прав (решение владельца 29.10 к модулю навыков): `find_tools`, `describe_any_tool`,
`list_assertions`, `describe_assertion`.

Каталог (`catalog.py`) показывает только доступное вызывающему; автору навыка или роли нужна вся поверхность системы:
какие тулы есть, какие у них аргументы, какими утверждениями ограничивать аргументы и с какими параметрами. Поэтому все
четыре — `only_direct_resolution`, как `list_all_tools`: навык их не выдаст, только прямое право роли. Поиск — по
словам запроса в имени, группе и описании (каждое слово — подстрока без учёта регистра; выше — у кого совпало больше
слов, при равенстве — по имени); выдача — не больше `[catalog].max_found` строк. Внутренние (без внешнего мира),
снапшот-контракт — рестарт (чтения), таймаут — как у каталога."""
from kernel.rules.schema import NODE, NODES, NODE_REF
from kernel.tools import ToolArgument
from modules.recognizer import state, texts
from modules.recognizer.rights import presentation
from modules.recognizer.tools import catalog

ONLY_DIRECT = ('only_direct_resolution', True)


def _words(query):
    return tuple(word.casefold() for word in (query or '').split())


def _ranked(items, words, haystack, name):
    """Элементы, где нашлось хоть одно слово (без слов — все), по убыванию числа совпавших слов, затем по имени →
    `(первые [catalog].max_found, сколько не вошло)`."""
    scored = []
    for item in items:
        text = haystack(item).casefold()
        score = sum(1 for word in words if word in text)
        if score or not words:
            scored.append((-score, name(item), item))
    scored.sort(key=lambda entry: entry[:2])
    limit = state.SETTINGS.catalog.max_found
    return [item for _score, _name, item in scored[:limit]], max(0, len(scored) - limit)


def _more(lines, rest):
    if rest:
        lines.append(texts.text('catalog.more', count=rest))
    return '\n'.join(lines)


def _first_line(text):
    return text.strip().split('\n', 1)[0] if text else ''


async def find_tools(query):
    ctx = state.CTX
    language, _ = presentation.preferences(ctx)
    tools = ctx.kernel_get_tools_atomic()
    roots = {}
    for tool in tools:
        try:
            roots[tool.name] = ctx.kernel_render_tool_description_non_atomic(tool, language)
        except presentation.UNAVAILABLE:
            roots[tool.name] = ''
    found, rest = _ranked(tools, _words(query),
                          lambda tool: f'{tool.name} {tool.group or ""} {roots[tool.name]}', lambda tool: tool.name)
    if not found:
        return texts.text('catalog.not_found', query=query)
    lines = [texts.text('catalog.found', query=query)]
    lines.extend(f'{tool.name} — {_first_line(roots[tool.name])}' for tool in found)
    return _more(lines, rest)


async def describe_any_tool(name):
    ctx = state.CTX
    found = ctx.kernel_find_tool_atomic(name, state.SETTINGS.detector.allow_aliases)
    if found is None:
        return texts.text('catalog.no_tool', name=name)
    tool = found[0]
    allowed = {item.name for item in catalog.accessible(ctx, catalog.caller(ctx))}
    marks = [texts.text('catalog.available' if tool.enabled and tool.name in allowed else 'catalog.unavailable')]
    if ONLY_DIRECT in tool.meta:
        marks.append(texts.text('catalog.direct_only'))
    language, _ = presentation.preferences(ctx)
    render = ctx.kernel_render_tool_description_non_atomic
    lines = catalog.describe_lines(tool, render(tool, language),
                                   ((arg, render(tool, language, argument=arg.name)) for arg in tool.arguments))
    if tool.help.root.children:
        lines.append('Registered sections:')
        lines.extend('# ' + child.path[-1] for child in tool.help.root.children.values())
    lines[0] = f'{lines[0]} ({", ".join(marks)})'
    return '\n'.join(lines)


async def list_assertions(query=None):
    ctx = state.CTX
    words = _words(query)
    found, rest = _ranked(ctx.kernel_get_assertions_atomic(), words, lambda item: f'{item.name} {item.description}',
                    lambda item: item.name)
    if not found:
        return texts.text('catalog.no_assertions', query=query)
    lines = [texts.text('catalog.assertions')]
    lines.extend(f'{item.name} — {_first_line(item.description)}' for item in found)
    return _more(lines, rest)


def _parameter_line(parameter):
    if parameter.kind in (NODE, NODES, NODE_REF):
        marks = [texts.text('catalog.nested')]
    else:
        marks = [parameter.kind]
    if parameter.choices:
        marks.append(texts.text('catalog.choices', values=', '.join(str(choice) for choice in parameter.choices)))
    marks.append(texts.text('catalog.required') if parameter.required
                 else texts.text('catalog.default', value=parameter.default))
    return f'- {parameter.name}: {", ".join(marks)}'


def _skeleton(assertion):
    lines = [f'assert: {assertion.name}']
    for parameter in assertion.schema.parameters:
        if parameter.kind == NODES:
            lines += [f'{parameter.name}:', '  - assert: <assertion>']
        elif parameter.kind in (NODE, NODE_REF):
            lines += [f'{parameter.name}:', '  assert: <assertion>']
        else:
            lines.append(f'{parameter.name}: <{parameter.kind}>')
    return lines


async def describe_assertion(name):
    ctx = state.CTX
    found = [item for item in ctx.kernel_get_assertions_atomic() if item.name == name]
    if not found:
        return texts.text('catalog.no_assertion', name=name)
    assertion = found[0]
    lines = [assertion.name, assertion.description]
    parameters = assertion.schema.parameters
    if parameters:
        lines.append(texts.text('catalog.parameters'))
        lines.extend(_parameter_line(parameter) for parameter in parameters)
    else:
        lines.append(texts.text('catalog.no_parameters'))
    lines.append(texts.text('catalog.skeleton'))
    lines.extend(_skeleton(assertion))
    return '\n'.join(lines)


def _argument(name, ru, en, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


def descriptors():
    """Регистрации тулов справочника (тело и дескриптор рядом; `main.py` только регистрирует)."""
    common = dict(required=False, meta=(ONLY_DIRECT,), default_timeout=catalog.CATALOG_TIMEOUT)
    query_ru, query_en = 'слова поиска через пробел', 'search words separated by spaces'
    return (
        (dict(name='find_tools',
              description={'ru': 'Поиск по всем тулам системы, доступным тебе и нет: слова запроса ищутся в имени, '
                                 'группе и описании тула. Нужен, чтобы написать право на тул. Только по прямому праву.',
                           'en': 'Search all tools of the system, available to you or not: the query words are '
                                 'looked up in the name, group and description of each tool. Use it to write a '
                                 'right to a tool. Direct right only.'},
              arguments=(_argument('query', query_ru, query_en),), **common), find_tools),
        (dict(name='describe_any_tool',
              description={'ru': 'Полное описание любого тула системы с аргументами, даже недоступного тебе. Нужен, '
                                 'чтобы написать право на тул. Только по прямому праву.',
                           'en': 'Full description of any tool of the system with its arguments, even one you cannot '
                                 'use. Use it to write a right to a tool. Direct right only.'},
              arguments=(_argument('name', 'имя тула', 'tool name'),), **common), describe_any_tool),
        (dict(name='list_assertions',
              description={'ru': 'Утверждения, из которых строятся ограничения аргументов в правах на тулы; со словами '
                                 'запроса — только подходящие. Только по прямому праву.',
                           'en': 'Assertions that constraints of tool arguments in rights are built from; with query '
                                 'words — only the matching ones. Direct right only.'},
              arguments=(_argument('query', 'слова поиска через пробел; без них — все',
                                   'search words separated by spaces; without them — all', optional=True),),
              **common), list_assertions),
        (dict(name='describe_assertion',
              description={'ru': 'Описание утверждения: параметры и скелет дерева для ограничения аргумента. Только '
                                 'по прямому праву.',
                           'en': 'Description of an assertion: its parameters and a tree skeleton for an argument '
                                 'constraint. Direct right only.'},
              arguments=(_argument('name', 'имя утверждения', 'assertion name'),), **common), describe_assertion),
    )


BODIES = {'find_tools': find_tools, 'describe_any_tool': describe_any_tool, 'list_assertions': list_assertions,
          'describe_assertion': describe_assertion}
