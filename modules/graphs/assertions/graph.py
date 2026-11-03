# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над описанием графа (письма головной сессии 03.11; решение владельца 03.11): роль ограничивает
аргумент `graph` тула `static_graph` по разобранному графу, а не по строке YAML.

Разбор — тот же `description.parse`, что у тула (лимиты, перечень узлов-программ, `{{self}}`): текст, который тул
отвергнет, утверждения не пропустят, и наоборот. Не граф — провал с честной причиной (какой узел, какая связь).
Разобранный вид (`description.view`) — словарь `nodes` / `links` / `program_cycle`; узел и связь — словари, над ними
вложенные пишутся обычным `dict.value_asserts`. Все синхронные: разбор — чистые вычисления над текстом с потолком
длины `[limits].max_graph_chars`.

- `graphs.is_graph` — текст — годное описание графа;
- `graphs.as_graph(inner)` — годное, и для разобранного вида верно `inner`;
- `graphs.nodes_count_in_range(kind, min, max)`; `graphs.each_node(kind, inner)`, `graphs.at_least_n_nodes(kind, n,
  inner)`, `graphs.at_most_n_nodes(kind, n, inner)` — `kind`: `agent` | `program` | `any`;
- `graphs.links_count_in_range(from_kind, to_kind, mutual, min, max)`; `graphs.each_link`, `graphs.at_least_n_links`,
  `graphs.at_most_n_links` — `from_kind` / `to_kind`: `agent` | `program` | `graph` | `any`; `mutual`: `yes` | `no` |
  `any` (направленная связь; «двусторонняя» — есть и обратная).

Короткие формы — те же разбор и вид, что у `as_graph`: равенство с композицией `as_graph` + `list.*` — тест."""
from kernel.rules import AssertionParameter
from kernel.rules import kit
from modules.graphs import description

ANY = 'any'
NODE_KINDS = (description.AGENT, description.PROGRAM, ANY)
LINK_KINDS = (description.AGENT, description.PROGRAM, description.GRAPH, ANY)
MUTUAL = ('yes', 'no', ANY)

INNER = AssertionParameter('inner', 'assertion')
KIND = AssertionParameter('kind', 'choice', choices=NODE_KINDS)
FROM_KIND = AssertionParameter('from_kind', 'choice', choices=LINK_KINDS)
TO_KIND = AssertionParameter('to_kind', 'choice', choices=LINK_KINDS)
MUTUAL_P = AssertionParameter('mutual', 'choice', choices=MUTUAL)
MIN = AssertionParameter('min', 'int')
MAX = AssertionParameter('max', 'int')
N = AssertionParameter('n', 'int')

KIND_WORDS = {'ru': {description.AGENT: 'агентов', description.PROGRAM: 'узлов-программ', ANY: 'узлов',
                     description.GRAPH: 'самого графа'},
              'en': {description.AGENT: 'agents', description.PROGRAM: 'program nodes', ANY: 'nodes',
                     description.GRAPH: 'the graph itself'}}
END_WORDS = {'ru': {description.AGENT: 'агента', description.PROGRAM: 'узла-программы', description.GRAPH: 'графа',
                    ANY: 'любого узла'},
             'en': {description.AGENT: 'an agent', description.PROGRAM: 'a program node',
                    description.GRAPH: 'the graph', ANY: 'any node'}}
MUTUAL_WORDS = {'ru': {'yes': 'двусторонних ', 'no': 'односторонних ', ANY: ''},
                'en': {'yes': 'two-way ', 'no': 'one-way ', ANY: ''}}


def _view(argument, ctx):
    """Текст → `(вид, None)` или `(None, причина)`: причина — та же, что дал бы тул."""
    try:
        return description.view(description.parse(argument)), None
    except description.GraphError as error:
        return None, kit.fail(ctx, f'не описание статичного графа: {error}', f'not a static graph description: {error}')


def _nodes(view, kind):
    return [node for node in view['nodes'] if kind == ANY or node['kind'] == kind]


def _links(view, from_kind, to_kind, mutual):
    return [link for link in view['links']
            if (from_kind == ANY or link['from_kind'] == from_kind) and (to_kind == ANY or link['to_kind'] == to_kind)
            and (mutual == ANY or link['mutual'] == (mutual == 'yes'))]


def _in_range(count, low, high, ctx, ru, en):
    if low <= count <= high:
        return True
    return kit.fail(ctx, f'{ru}: {count}, допустимо от {low} до {high}', f'{en}: {count}, allowed {low} to {high}')


# --- тела ---

def is_graph(argument, ctx):
    _view_value, reason = _view(argument, ctx)
    return True if reason is None else reason


def as_graph(argument, inner, ctx):
    view, reason = _view(argument, ctx)
    if reason is not None:
        return reason
    return (yield from kit.transform(view, inner, ctx, ('разобранного графа', 'the parsed graph')))


def nodes_count_in_range(argument, kind, min, max, ctx):                # имена min/max — конвенция каталога
    view, reason = _view(argument, ctx)
    if reason is not None:
        return reason
    return _in_range(len(_nodes(view, kind)), min, max, ctx, f'{KIND_WORDS["ru"][kind]} в графе',
                     f'{KIND_WORDS["en"][kind]} in the graph')


def links_count_in_range(argument, from_kind, to_kind, mutual, min, max, ctx):
    view, reason = _view(argument, ctx)
    if reason is not None:
        return reason
    return _in_range(len(_links(view, from_kind, to_kind, mutual)), min, max, ctx, 'таких связей в графе',
                     'such links in the graph')


def _quantified_nodes(argument, kind, inner, mode, n, ctx):
    view, reason = _view(argument, ctx)
    if reason is not None:
        return reason
    items = ((node['name'], inner, node) for node in _nodes(view, kind))
    return (yield from kit.quantify(items, inner, mode, n, ctx, (KIND_WORDS['ru'][kind], KIND_WORDS['en'][kind])))


def _quantified_links(argument, from_kind, to_kind, mutual, inner, mode, n, ctx):
    view, reason = _view(argument, ctx)
    if reason is not None:
        return reason
    items = ((f'{link["from"]}→{link["to"]}', inner, link) for link in _links(view, from_kind, to_kind, mutual))
    return (yield from kit.quantify(items, inner, mode, n, ctx, ('связей', 'links')))


def each_node(argument, kind, inner, ctx):
    return (yield from _quantified_nodes(argument, kind, inner, kit.EACH, 0, ctx))


def at_least_n_nodes(argument, kind, n, inner, ctx):
    return (yield from _quantified_nodes(argument, kind, inner, kit.AT_LEAST, n, ctx))


def at_most_n_nodes(argument, kind, n, inner, ctx):
    return (yield from _quantified_nodes(argument, kind, inner, kit.AT_MOST, n, ctx))


def each_link(argument, from_kind, to_kind, mutual, inner, ctx):
    return (yield from _quantified_links(argument, from_kind, to_kind, mutual, inner, kit.EACH, 0, ctx))


def at_least_n_links(argument, from_kind, to_kind, mutual, n, inner, ctx):
    return (yield from _quantified_links(argument, from_kind, to_kind, mutual, inner, kit.AT_LEAST, n, ctx))


def at_most_n_links(argument, from_kind, to_kind, mutual, n, inner, ctx):
    return (yield from _quantified_links(argument, from_kind, to_kind, mutual, inner, kit.AT_MOST, n, ctx))


# --- прозы ---

def _kind(language, params):
    return KIND_WORDS[language][params['kind']]


def _link_words(language, params):
    return (f'{MUTUAL_WORDS[language][params["mutual"]]}'
            + (f'связей от {END_WORDS["ru"][params["from_kind"]]} к {END_WORDS["ru"][params["to_kind"]]}'
               if language == 'ru' else
               f'links from {END_WORDS["en"][params["from_kind"]]} to {END_WORDS["en"][params["to_kind"]]}'))


PROSES = {
    'graphs.is_graph': {'ru': lambda p: 'текст — годное описание статичного графа',
                        'en': lambda p: 'the text is a valid static graph description'},
    'graphs.as_graph': {'ru': lambda p: f'текст — годное описание графа, и для разобранного графа верно: {p["inner"]}',
                        'en': lambda p: f'the text is a valid graph description, and for the parsed graph: '
                                        f'{p["inner"]}'},
    'graphs.nodes_count_in_range': {
        'ru': lambda p: f'в графе {_kind("ru", p)} от {p["min"]} до {p["max"]}',
        'en': lambda p: f'the graph has from {p["min"]} to {p["max"]} {_kind("en", p)}'},
    'graphs.each_node': {'ru': lambda p: f'для каждого из {_kind("ru", p)} графа верно: {p["inner"]}',
                         'en': lambda p: f'for each of the graph {_kind("en", p)}: {p["inner"]}'},
    'graphs.at_least_n_nodes': {
        'ru': lambda p: f'не менее чем для {p["n"]} {_kind("ru", p)} графа верно: {p["inner"]}',
        'en': lambda p: f'for at least {p["n"]} graph {_kind("en", p)}: {p["inner"]}'},
    'graphs.at_most_n_nodes': {
        'ru': lambda p: f'не более чем для {p["n"]} {_kind("ru", p)} графа верно: {p["inner"]}',
        'en': lambda p: f'for at most {p["n"]} graph {_kind("en", p)}: {p["inner"]}'},
    'graphs.links_count_in_range': {
        'ru': lambda p: f'в графе {_link_words("ru", p)} от {p["min"]} до {p["max"]}',
        'en': lambda p: f'the graph has from {p["min"]} to {p["max"]} {_link_words("en", p)}'},
    'graphs.each_link': {'ru': lambda p: f'для каждой из {_link_words("ru", p)} верно: {p["inner"]}',
                         'en': lambda p: f'for each of the {_link_words("en", p)}: {p["inner"]}'},
    'graphs.at_least_n_links': {
        'ru': lambda p: f'не менее чем для {p["n"]} {_link_words("ru", p)} верно: {p["inner"]}',
        'en': lambda p: f'for at least {p["n"]} {_link_words("en", p)}: {p["inner"]}'},
    'graphs.at_most_n_links': {
        'ru': lambda p: f'не более чем для {p["n"]} {_link_words("ru", p)} верно: {p["inner"]}',
        'en': lambda p: f'for at most {p["n"]} {_link_words("en", p)}: {p["inner"]}'},
}


def _descriptor(name, body, schema, what):
    return dict(name=name, body=body, schema=schema, sync_allowed=True, description=what, prose=PROSES[name])


LINK_SCHEMA = (FROM_KIND, TO_KIND, MUTUAL_P)
ASSERTIONS = (
    _descriptor('graphs.is_graph', is_graph, (), 'текст — описание статичного графа, которое примет static_graph'),
    _descriptor('graphs.as_graph', as_graph, (INNER,),
                'текст — граф; разобранный вид {nodes, links, program_cycle} проверяется вложенным'),
    _descriptor('graphs.nodes_count_in_range', nodes_count_in_range, (KIND, MIN, MAX),
                'число узлов вида kind (agent / program / any) в диапазоне'),
    _descriptor('graphs.each_node', each_node, (KIND, INNER), 'для каждого узла вида kind верно вложенное'),
    _descriptor('graphs.at_least_n_nodes', at_least_n_nodes, (KIND, N, INNER),
                'вложенное верно не менее чем для n узлов вида kind'),
    _descriptor('graphs.at_most_n_nodes', at_most_n_nodes, (KIND, N, INNER),
                'вложенное верно не более чем для n узлов вида kind'),
    _descriptor('graphs.links_count_in_range', links_count_in_range, LINK_SCHEMA + (MIN, MAX),
                'число направленных связей с концами этих видов (agent / program / graph / any) в диапазоне'),
    _descriptor('graphs.each_link', each_link, LINK_SCHEMA + (INNER,), 'для каждой такой связи верно вложенное'),
    _descriptor('graphs.at_least_n_links', at_least_n_links, LINK_SCHEMA + (N, INNER),
                'вложенное верно не менее чем для n таких связей'),
    _descriptor('graphs.at_most_n_links', at_most_n_links, LINK_SCHEMA + (N, INNER),
                'вложенное верно не более чем для n таких связей'),
)
