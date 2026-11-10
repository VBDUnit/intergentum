# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Описание графа — разбор и разобранный вид (ТЗ graphs §4; письма головной сессии 03.11).

**Один разбор на всех**: тул графа (`graph_io` / `static_graph`) и утверждения над описанием (`graphs.*`) зовут одну
`parse` — те же лимиты, тот же закрытый перечень узлов-программ, тот же `{{self}}`. Два разборщика разошлись бы, и
утверждение пропустило бы текст, который тул прочтёт иначе.

`{{self}}` — сам корень графа; узнаётся только как конец связи, целиком (`"{{self}}"`), заменой, без шаблонизатора:
тексты задач, промптов и программ не трогаются. Разбор синхронный и чистый: текст YAML дверью ядра → проверки → `Graph`.

**Что такое граф** (решение владельца 10.11): несколько участников, которые передают работу друг другу по заданным
связям, и среди них хотя бы один агент. Поэтому узлов не меньше двух и агентов не меньше одного: «граф» из одного
скрипта — это запуск скрипта, для него есть тулы исполнения кода, а не граф.

**Разобранный вид** (`view`) — словарь для авторов ролей, ключи — стабильный контракт:
- `nodes` — узлы: `name`, `kind` (`agent` | `program`); агент — `role`, `additional_roles`, `prompt`, `task` (пустые —
  `""` / `[]`); программа — `tool`, `script`, `description` и прочие аргументы тула узла; у всех — `out`, `in` (число
  направленных связей из узла и в узел), `isolated` (ни одной), `reaches_graph` (есть путь по связям до графа);
- `links` — направленные связи после раскрытия `direction`: `from`, `to` (имена; граф — `{{self}}`), `from_kind`,
  `to_kind` (`agent` | `program` | `graph`), `mutual` (обратная тоже есть), `description`;
- `program_cycle` — есть цикл целиком из узлов-программ (две программы, пишущие друг другу, крутятся вечно)."""
import collections
import dataclasses

from modules.graphs import state, texts
from modules.graphs.tools import node

SELF = '{{self}}'
FORWARD, BACKWARD, BOTH = 'forward', 'backward', 'both'
DIRECTIONS = (FORWARD, BACKWARD, BOTH)
AGENT, PROGRAM, GRAPH = 'agent', 'program', 'graph'
#: Меньше узлов — не граф (решение владельца 10.11): граф нужен, когда несколько участников передают работу друг другу.
MIN_NODES = 2
#: Закрытый перечень видов узлов-программ — тулы узлов модуля, из их же дескрипторов (новый вид сразу попадает в разбор
#: и в разобранный вид).
NODE_TOOLS = tuple(descriptor['name'] for descriptor, _body in node.TOOLS)
AGENT_FIELDS = ('role', 'prompt', 'task')


class GraphError(ValueError):
    """Описание не годится — честная причина (какой узел, какая связь)."""


@dataclasses.dataclass(frozen=True)
class Graph:
    nodes: dict           # имя → словарь узла как написан (имя обрезано)
    links: tuple          # (от, к, описание) — направленные, `{{self}}` как есть


def _pairs(first, second, direction):
    if direction == FORWARD:
        return ((first, second),)
    if direction == BACKWARD:
        return ((second, first),)
    return ((first, second), (second, first))


def parse(text):
    """Текст описания → `Graph`; не годится — `GraphError` с причиной."""
    limit = state.SETTINGS.limits.max_graph_chars
    if not isinstance(text, str):
        raise GraphError(texts.text('graph_not_text'))
    if len(text) > limit:
        raise GraphError(texts.text('graph_too_long', limit=limit))
    try:
        data = state.CTX.kernel_load_yaml_non_atomic(text)
    except ValueError as error:
        raise GraphError(texts.text('graph_bad_yaml', error=error)) from None
    if not isinstance(data, dict) or not isinstance(data.get('nodes'), list) or not data['nodes']:
        raise GraphError(texts.text('graph_no_nodes'))
    nodes, links = data['nodes'], data.get('links') or []
    if not isinstance(links, list):
        raise GraphError(texts.text('graph_bad_links'))
    limits = state.SETTINGS.limits
    if len(nodes) > limits.max_nodes_per_graph:
        raise GraphError(texts.text('graph_too_many_nodes', limit=limits.max_nodes_per_graph))
    if len(links) > limits.max_links_per_graph:
        raise GraphError(texts.text('graph_too_many_links', limit=limits.max_links_per_graph))
    names = {}
    for item in nodes:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not item['name'].strip():
            raise GraphError(texts.text('graph_node_without_name'))
        name = item['name'].strip()
        if name in names or name == SELF:
            raise GraphError(texts.text('graph_duplicate_name', name=name))
        kind = item.get('node')
        if kind is not None and kind not in NODE_TOOLS:
            raise GraphError(texts.text('graph_unknown_node', name=name, kind=kind, known=', '.join(NODE_TOOLS)))
        if kind is None and not any(isinstance(item.get(field), str) and item[field].strip()
                                    for field in ('role', 'prompt')):
            raise GraphError(texts.text('graph_agent_empty', name=name))
        roles = item.get('additional_roles', [])
        if kind is None and (not isinstance(roles, list) or not all(isinstance(role, str) for role in roles)):
            raise GraphError(texts.text('graph_bad_additional_roles', name=name))
        names[name] = dict(item, name=name)
    # Граф — это несколько агентов, которые обмениваются письмами по заданным связям (решение владельца 10.11, трасса
    # `obsidian`: агент запускал граф из одного узла-программы, чтобы прогнать скрипт). Один узел — не граф; граф без
    # агентов — конвейер программ без того, кто думает.
    if len(names) < MIN_NODES:
        raise GraphError(texts.text('graph_too_few_nodes', minimum=MIN_NODES))
    if not any(item.get('node') is None for item in names.values()):
        raise GraphError(texts.text('graph_no_agents'))
    pairs = []
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get('between'), list) or len(link['between']) != 2:
            raise GraphError(texts.text('graph_bad_link', link=link))
        ends = [str(end).strip() for end in link['between']]
        description = str(link.get('description') or '').strip()
        if not description:
            raise GraphError(texts.text('graph_link_without_description', link=link))
        direction = str(link.get('direction') or FORWARD).strip().casefold()
        if direction not in DIRECTIONS:
            raise GraphError(texts.text('graph_bad_direction', link=link, value=direction))
        for end in ends:
            if end not in names and end != SELF:
                raise GraphError(texts.text('graph_unknown_end', name=end))
        for first, second in _pairs(ends[0], ends[1], direction):
            if first == second:
                raise GraphError(texts.text('graph_self_link', name=first))
            pairs.append((first, second, description))
    return Graph(names, tuple(pairs))


def node_arguments(item):
    """Аргументы тула узла-программы — всё, кроме имени и вида."""
    return {key: value for key, value in item.items() if key not in ('name', 'node')}


def _kind_of(graph, name):
    if name == SELF:
        return GRAPH
    return PROGRAM if graph.nodes[name].get('node') else AGENT


def view(graph):
    """`Graph` → разобранный вид для утверждений (см. шапку файла)."""
    directed = {(first, second) for first, second, _ in graph.links}
    out_count, in_count = collections.Counter(), collections.Counter()
    adjacency = collections.defaultdict(set)
    for first, second, _ in graph.links:
        out_count[first] += 1
        in_count[second] += 1
        adjacency[first].add(second)
    reach = _reaching_graph(graph, adjacency)
    nodes = []
    for name, item in graph.nodes.items():
        entry = {'name': name, 'kind': _kind_of(graph, name), 'out': out_count[name], 'in': in_count[name],
                 'isolated': out_count[name] == 0 and in_count[name] == 0, 'reaches_graph': name in reach}
        if entry['kind'] == AGENT:
            entry.update(role=str(item.get('role') or ''), additional_roles=list(item.get('additional_roles') or []),
                         prompt=str(item.get('prompt') or ''), task=str(item.get('task') or ''))
        else:
            arguments = {key: str(value) for key, value in node_arguments(item).items()}
            entry.update(arguments, tool=item['node'], script=arguments.get('script', ''),
                         description=arguments.get('description', ''))
        nodes.append(entry)
    links = [{'from': first, 'to': second, 'from_kind': _kind_of(graph, first), 'to_kind': _kind_of(graph, second),
              'mutual': (second, first) in directed, 'description': description}
             for first, second, description in graph.links]
    return {'nodes': nodes, 'links': links, 'program_cycle': _program_cycle(graph, adjacency)}


def _reaching_graph(graph, adjacency):
    """Имена узлов, из которых есть путь по связям до `{{self}}` (обратный обход от графа)."""
    reverse = collections.defaultdict(set)
    for first, targets in adjacency.items():
        for second in targets:
            reverse[second].add(first)
    seen, stack = set(), [SELF]
    while stack:
        current = stack.pop()
        for previous in reverse[current]:
            if previous not in seen:
                seen.add(previous)
                stack.append(previous)
    return seen


def _program_cycle(graph, adjacency):
    """Есть ли цикл по связям только между узлами-программами (обход в глубину с тремя цветами)."""
    programs = {name for name in graph.nodes if graph.nodes[name].get('node')}
    color = dict.fromkeys(programs, 0)
    for start in programs:
        if color[start]:
            continue
        stack = [(start, iter(sorted(target for target in adjacency[start] if target in programs)))]
        color[start] = 1
        while stack:
            current, targets = stack[-1]
            following = next(targets, None)
            if following is None:
                color[current] = 2
                stack.pop()
            elif color[following] == 1:
                return True
            elif color[following] == 0:
                color[following] = 1
                stack.append((following, iter(sorted(t for t in adjacency[following] if t in programs))))
    return False
