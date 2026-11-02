# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граф целиком — `graph_io` (в текущей комнате; сам — вход и выход графа) и `static_graph` (в своей новой комнате,
корень — `graph_io`) (ТЗ graphs §4; решения владельца 02.11).

Описание — YAML: `nodes` (агенты: `role` и/или `prompt`, `task`; узлы-программы: `node` — имя тула узла и его
аргументы) и `links` (`between: [a, b]`, `direction`, `description`). `{{self}}` — сам корень: шаблонизатор ядра
рендерит только концы связей. Тело `graph_io`: проверка описания целиком → проверка прав **вызвавшего** на каждый узел
(«мог бы он сам вызвать `create_agent` / тул узла с этими аргументами?» — распознаватель) → агенты (роль — сборкой
ролей, метка ожидаемого молчания) и узлы (вызовом тула узла в свою ленту, тул-в-туле) → связи (общая `edges.connect`)
→ задачи агентам → маршрутизатор: письмо снаружи — по исходящим связям корня, письмо узла корню — ответ графа (корень
завершается, узлы сносятся). Ошибка после начала создания — компенсация: созданное сносится.

`static_graph`: комната дверью ядра `kernel_create_tool_room_atomic` с корнем `graph_io`; ответ комнаты пересылка кладёт
в ленту `static_graph` — он и становится ответом тула.

Снапшот-контракт — РЕСТАРТ со сверкой: состав графа (имя → id) — отметкой `tool_state` в своей ленте; есть — узлы не
создаются заново, корень продолжает маршрутизацию."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AgentActivityParams, RoomActivity, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.graphs import common, state, texts
from modules.graphs.common import argument
from modules.graphs.tools import edges, node

SELF = '{{self}}'
IDLE_KEY = 'idle_guard.inactivity_expected'
CREATE_AGENT = 'create_agent'
ROLES_BUILD = 'roles_build'
COMPOSITION_KEY = 'tool_state'
GRAPH_IO = 'graph_io'
STATIC_GRAPH = 'static_graph'
NODE_TOOLS = tuple(descriptor['name'] for descriptor, _body in node.TOOLS)
AGENT_FIELDS = ('role', 'prompt', 'task')


class GraphError(ValueError):
    """Описание или создание графа не годится — текст вызвавшему."""


# --- разбор описания ---

def _parse(text):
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
        if name in names:
            raise GraphError(texts.text('graph_duplicate_name', name=name))
        kind = item.get('node')
        if kind is not None and kind not in NODE_TOOLS:
            raise GraphError(texts.text('graph_unknown_node', name=name, kind=kind, known=', '.join(NODE_TOOLS)))
        if kind is None and not any(isinstance(item.get(field), str) and item[field].strip()
                                    for field in ('role', 'prompt')):
            raise GraphError(texts.text('graph_agent_empty', name=name))
        names[name] = item
    return names, links


async def _ends(links, root_value):
    """Связи → `[(от, к, описание)]` по именам (`{{self}}` — id корня, шаблонизатором ядра)."""
    out = []
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get('between'), list) or len(link['between']) != 2:
            raise GraphError(texts.text('graph_bad_link', link=link))
        ends = [await state.CTX.kernel_render_text_async(str(end), {'self': root_value}) for end in link['between']]
        description = str(link.get('description') or '').strip()
        if not description:
            raise GraphError(texts.text('graph_link_without_description', link=link))
        direction = str(link.get('direction') or edges.FORWARD).strip().casefold()
        if direction not in edges.DIRECTIONS:
            raise GraphError(texts.refusal('bad_direction', value=direction))
        for first, second in edges._pairs(ends[0], ends[1], direction):
            out.append((first.strip(), second.strip(), description))
    return out


# --- права вызвавшего ---

def _caller(me_activity):
    """Кто вызвал граф: эмиттер `graph_io`; корень комнаты `static_graph` — вверх через комнату и сам `static_graph`."""
    current = me_activity.emitter_id
    while current is not None:
        found = state.CTX.kernel_find_activity_atomic(current)
        if found is None:
            return None
        if not isinstance(found, RoomActivity) and getattr(found, 'tool_name', None) != STATIC_GRAPH:
            return current
        current = found.emitter_id
    return None


def _node_arguments(item):
    return {key: value for key, value in item.items() if key not in ('name', 'node')}


def _check_rights(caller_id, names):
    refused = []
    for name, item in names.items():
        if item.get('node'):
            tool, arguments = item['node'], _node_arguments(item)
        else:
            tool, arguments = CREATE_AGENT, ({'role': item['role']} if item.get('role') else {})
        verdict = common.recognizer_allows(caller_id, tool, arguments) if caller_id is not None else None
        if verdict is not True:
            refused.append(f'{name} ({tool})')
    if refused:
        raise GraphError(texts.text('graph_not_allowed', nodes=', '.join(refused)))


# --- создание ---

async def _agent(me_activity, item):
    ctx = state.CTX
    messages = ()
    if item.get('role'):
        if not ctx.kernel_module_exists_atomic(common.ROLES) or not any(
                info.name == ROLES_BUILD and info.function_class == FUNCTION_ASYNC
                for info in ctx.kernel_get_module_public_functions_atomic(common.ROLES)):
            raise common.RolesMissing(ROLES_BUILD)
        messages = tuple(await ctx.kernel_call_module_function_async(common.ROLES, ROLES_BUILD, item['role'], None))
    if item.get('prompt'):
        messages += (Message((TextChunk(str(item['prompt'])),), author=me_activity.id),)
    params = AgentActivityParams(((AREA_GLOBAL, IDLE_KEY, True),), start_messages=messages)
    return ctx.kernel_create_agent_activity_atomic(me_activity.room_id, params)


async def _node(me_activity, item):
    """Узел-программа вызовом его тула в своей ленте; id — автор слота под вызовом."""
    ctx = state.CTX
    await node.grant_self(me_activity, item['node'])
    arguments = tuple((key, str(value)) for key, value in _node_arguments(item).items())
    text = ctx.kernel_generate_tool_call_text_atomic(item['node'], arguments)
    message = Message((TextChunk(text),), author=me_activity.id)
    message.meta.set(AREA_SEMILOCAL, COMPOSITION_KEY, {'node': item['name']})
    call_id = ctx.kernel_add_message_atomic(me_activity.id, message)
    messages = ctx.kernel_get_feed_snapshot_non_atomic(me_activity.id).messages
    ids = [item.id for item in messages]
    after = messages[ids.index(call_id) + 1] if call_id in ids and ids.index(call_id) + 1 < len(ids) else None
    if after is None or after.author is None or after.author == me_activity.id or after.chunks:
        raise GraphError(texts.text('graph_node_not_started', name=item['name'],
                                    reason=node.text_of(after) if after is not None else '—'))
    return after.author


def _composition(me_activity):
    for message in state.CTX.kernel_get_feed_snapshot_non_atomic(me_activity.id).messages:
        for key, value in message.meta:
            if key.name == COMPOSITION_KEY and key.owner == common.MODULE and isinstance(value, dict) \
                    and 'graph' in value:
                return {name: common.parse_id(raw)[0] for name, raw in value['graph'].items()}
    return None


def _remember(me_activity, created):
    message = Message((TextChunk(texts.text('graph_created', count=len(created))),), author=me_activity.id)
    message.meta.set(AREA_SEMILOCAL, COMPOSITION_KEY, {'graph': {name: value.value for name, value in created.items()}})
    state.CTX.kernel_add_message_atomic(me_activity.id, message)


async def _compensate(created):
    orphans = []
    for activity_id in created.values():
        if state.CTX.kernel_activity_exists_atomic(activity_id):
            try:
                await state.CTX.kernel_delete_activity_async(activity_id)
            except ActivityNotFoundError:
                continue                                    # ушла сама между проверкой и сносом — снос не нужен
            if state.CTX.kernel_activity_exists_atomic(activity_id):
                orphans.append(activity_id.value)
    if orphans:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'graphs.compensation_failed', {'orphans': orphans})


async def _build(me_activity, graph):
    names, links = _parse(graph)
    pairs = await _ends(links, me_activity.id.value)
    known = set(names) | {me_activity.id.value}
    for first, second, _description in pairs:
        for end in (first, second):
            if end not in known:
                raise GraphError(texts.text('graph_unknown_end', name=end))
    _check_rights(_caller(me_activity), names)
    created = {}
    try:
        for name, item in names.items():
            created[name] = await (_node(me_activity, item) if item.get('node') else _agent(me_activity, item))
        ids = dict(created, **{me_activity.id.value: me_activity.id})
        for first, second, description in pairs:
            sender, _refusal = common.alive(ids[first])
            target, _refusal = common.alive(ids[second])
            if sender is None or target is None:
                raise GraphError(texts.text('graph_node_gone', name=first if sender is None else second))
            await edges.connect(sender, target, description, edges.SEND)
        for name, item in names.items():
            if not item.get('node') and item.get('task'):
                state.CTX.kernel_add_message_atomic(created[name], Message((TextChunk(str(item['task'])),),
                                                                           author=me_activity.id))
    except (GraphError, ValueError, common.RolesMissing):
        await _compensate(created)
        raise
    _remember(me_activity, created)
    state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'graphs.created', {
        'root': me_activity.id.value, 'nodes': {name: value.value for name, value in created.items()},
        'links': len(pairs)})
    return created


# --- маршрутизатор ---

def _targets_of_root(me_activity, created):
    """Куда корень вправе писать: узлы графа, которым распознаватель пропустил бы `send_message` корня."""
    return [activity_id for activity_id in created.values()
            if common.recognizer_allows(me_activity.id, edges.SEND, {common.TARGET_ARGUMENT: activity_id.value})]


async def graph_io(graph, task=None):
    me_activity = common.me()
    created = _composition(me_activity)
    if created is None:
        try:
            created = await _build(me_activity, graph)
        except common.RolesMissing:
            return texts.refusal('no_roles')
        except GraphError as error:
            return texts.text('refused', reason=error)
        except ValueError as error:
            return texts.text('refused', reason=texts.text('graph_failed', reason=error))
    router = node.Router(me_activity, set(created.values()))
    try:
        if task and not router.started():
            router.forward_outside(task, _targets_of_root(me_activity, created))
        while True:
            message, letter = await router.next_letter()
            sender = common.parse_id(letter['from'])[0] if letter.get('from') else None
            if sender in created.values():
                router.finish(message, letter['text'])
                return None
            router.forward_outside(letter['text'], _targets_of_root(me_activity, created), message.id)
    finally:
        state.forget_node(me_activity.id)
        for activity_id in created.values():
            if state.CTX.kernel_activity_exists_atomic(activity_id):
                await state.CTX.kernel_delete_activity_async(activity_id)


async def static_graph(graph, task=None):
    """Граф в своей комнате: корень — `graph_io` с тем же описанием; ответ комнаты — ответ тула."""
    ctx = state.CTX
    me_activity = common.me()
    arguments = (('graph', graph),) + ((('task', task),) if task else ())
    room_id = ctx.kernel_create_tool_room_atomic(me_activity.id, ToolLaunchParams(GRAPH_IO, arguments))
    await ctx.kernel_wait_activity_gone_async(room_id)
    return None


GRAPH = argument('graph', 'описание графа YAML: nodes (агенты с role/prompt/task или узлы-программы node: <тул узла> с '
                          'его аргументами) и links (between: [a, b], direction: forward|backward|both, description); '
                          '{{{self}}} — сам граф: ему пишут снаружи, от него — ответ',
                 'the graph description in YAML: nodes (agents with role/prompt/task or program nodes node: <node '
                 'tool> with its arguments) and links (between: [a, b], direction: forward|backward|both, '
                 'description); {{{self}}} is the graph itself: it is written to from outside, its answer comes from it')
TASK = argument('task', 'задача графу — первое письмо по связям от {{{self}}}', 'the task for the graph — the '
                                                                               'first letter over the links from '
                                                                               '{{{self}}}',
                optional=True)
META = (('only_direct_resolution', True),)
NODES_RU = ('Узлы: агент (role — роль, prompt — свой промпт, task — задача); script_node_python_simple — Python для '
            'расчётов и разбора текста; script_node_python — Python с пакетами из каталога, без доступа к машине; '
            'script_node_python_full — настоящий Python, полный доступ к машине. Узел-программа получает письмо '
            'переменными message и sender, ответ — первой строкой адресат, дальше текст, либо одна строка — ответ '
            'отправителю.')
NODES_EN = ('Nodes: an agent (role — a role, prompt — an own prompt, task — a task); script_node_python_simple — Python '
            'for calculations and text parsing; script_node_python — Python with packages from the catalogue, without '
            'access to the machine; script_node_python_full — real Python, full access to the machine. A program node '
            'gets the letter as variables message and sender; the answer — the addressee on the first line, then the '
            'text, or one line — the answer to the sender.')
FORMAT_RU = ('Пример:\nnodes:\n  - name: analyst\n    role: analyst\n  - name: upper\n    node: '
             'script_node_python_simple\n    script: message.upper()\nlinks:\n  - between: ["{{{self}}}", analyst]\n    '
             'direction: both\n    description: задача и ответ')
FORMAT_EN = ('Example:\nnodes:\n  - name: analyst\n    role: analyst\n  - name: upper\n    node: '
             'script_node_python_simple\n    script: message.upper()\nlinks:\n  - between: ["{{{self}}}", analyst]\n    '
             'direction: both\n    description: the task and the answer')


def _lod(head, nodes, sample):
    return f'{head}{{{{#lod}}}} {nodes}\n{sample}{{{{#or}}}} {nodes}{{{{#or}}}}{{{{/lod}}}}'


STATIC_GRAPH_TOOL = dict(
    name=STATIC_GRAPH,
    description={'ru': _lod('Создать в отдельной комнате граф: агенты и узлы-программы, у каждого строго свои адресаты. '
                            'Ответ графа — то, что узел напишет самому графу ({{{self}}}).', NODES_RU, FORMAT_RU),
                 'en': _lod('Create a graph in a separate room: agents and program nodes, each with strictly its own '
                            'addressees. The answer of the graph is what a node writes to the graph itself ({{self}}).',
                            NODES_EN, FORMAT_EN)},
    arguments=(GRAPH, TASK), group='graphs', external=True, meta=META, required=False, default_timeout=0)
GRAPH_IO_TOOL = dict(
    name=GRAPH_IO,
    description={'ru': 'Граф в текущей комнате; корень графа — этот тул (вход и выход). Агенту роли его не дают: агентам — '
                       'static_graph.',
                 'en': 'A graph in the current room; the root of the graph is this tool (input and output). Roles do not '
                       'give it to agents: for agents — static_graph.'},
    arguments=(GRAPH, TASK), group='graphs', external=True, meta=META, required=False, default_timeout=0)

TOOLS = ((GRAPH_IO_TOOL, graph_io), (STATIC_GRAPH_TOOL, static_graph))
