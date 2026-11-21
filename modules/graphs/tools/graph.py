# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граф целиком — `graph_io` (в текущей комнате; сам — вход и выход графа) и `static_graph` (в своей новой комнате,
корень — `graph_io`) (ТЗ graphs §4; решения владельца 02.11).

Описание — YAML (разбор — `description.parse`, общий с утверждениями `graphs.*`): `nodes` (агенты: `role` и/или
`prompt`, `additional_roles`, `task`; узлы-программы: `node` — имя тула узла и его аргументы) и `links`
(`between: [a, b]`, `direction`, `description`). `{{self}}` — сам корень. Тело `graph_io`: разбор целиком → агенты
(роль — сборкой ролей, метка ожидаемого молчания по настройке) и узлы (дверью ядра, ребёнком корня) — у всех id с
хвостом-именем узла (`id_tail`) → связи (общая `edges.connect`) → задачи агентам. От вызвавшего — только право на сам тул графа
(решение владельца 03.11: корень — доверенный код, права узлам печатает сам) → маршрутизатор. Письмо снаружи идёт по
исходящим связям корня. Текст и вложения итогового письма узла становятся результатом тула после сноса узлов.
Ошибка после начала создания запускает компенсацию с удалением созданных узлов.

`static_graph` — **фоновый сам по себе** (решения владельца 09.11, трасса `raleigh`: формат «`run_in_background` и
вызов за ним в одном сообщении» модели с нативными вызовами не даётся): комната дверью ядра
`kernel_create_tool_room_atomic` с корнем `graph_io`, ответ тула — сразу «граф запущен», тело кончается. Комната живёт
дальше без живого эмиттера; её ответ, когда граф закончит, пересылка эскалирует ближайшему живому предку — вызвавшему
агенту (концепт 110 §7 и §7.1: тот же путь, что у `run_in_background`, своей механики нет).

Снапшот-контракт — РЕСТАРТ со сверкой: состав графа (имя → id) — сообщением состояния `graphs: graph` в своей ленте
(`composition.py`); есть — узлы не создаются заново, корень продолжает маршрутизацию."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgumentsError, ToolDisabledError, ToolNotFoundError
from modules.graphs import common, composition, description, state, texts
from modules.graphs.description import GraphError
from modules.graphs.common import argument
from modules.graphs.tools import edges, node

IDLE_KEY = 'idle_guard.inactivity_expected'
ROLES_BUILD = 'roles_build'
GRAPH_IO = 'graph_io'
STATIC_GRAPH = 'static_graph'
#: Хвост id корня графа (`graph_io`), созданного `static_graph`: узлы видят его в `addresses` под этим именем.
ROOT_TAIL = 'self'


# --- создание ---

async def _agent(me_activity, item):
    """Агент графа — дверью ядра в своей комнате; id с хвостом-именем узла (`agent_…__<имя>`)."""
    ctx = state.CTX
    messages = ()
    if item.get('role'):
        if not ctx.kernel_module_exists_atomic(common.ROLES) or not any(
                info.name == ROLES_BUILD and info.function_class == FUNCTION_ASYNC
                for info in ctx.kernel_get_module_public_functions_atomic(common.ROLES)):
            raise common.RolesMissing(ROLES_BUILD)
        messages = tuple(await ctx.kernel_call_module_function_async(
            common.ROLES, ROLES_BUILD, item['role'], None, list(item.get('additional_roles') or [])))
    if item.get('prompt'):
        messages += (Message((TextChunk(str(item['prompt'])),), author=me_activity.id),)
    meta = ((AREA_GLOBAL, IDLE_KEY, True),) if state.SETTINGS.allow_indefinite_agent_wait else ()
    params = AgentActivityParams(meta, start_messages=messages, id_tail=item['name'])
    return ctx.kernel_create_agent_activity_atomic(me_activity.room_id, params)


def _node(me_activity, item):
    """Узел-программа — дверью ядра, ребёнком корня; id с хвостом-именем узла (`tool_…__<имя>`). Корень — доверенный
    код: права узлу на тул исполнения узел печатает себе сам, от вызвавшего граф ничего не требуется (решение 03.11)."""
    arguments = tuple((key, str(value)) for key, value in description.node_arguments(item).items())
    try:
        return state.CTX.kernel_create_tool_activity_atomic(
            me_activity.id, ToolLaunchParams(item['node'], arguments, id_tail=item['name']))
    except (ToolArgumentsError, ToolNotFoundError, ToolDisabledError) as error:
        raise GraphError(texts.text('graph_node_not_started', name=item['name'], reason=error)) from None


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
    parsed = description.parse(graph)
    names, pairs = parsed.nodes, parsed.links
    created = {}
    try:
        for name, item in names.items():
            created[name] = _node(me_activity, item) if item.get('node') else await _agent(me_activity, item)
        ids = dict(created, **{description.SELF: me_activity.id})
        for first, second, text in pairs:
            sender, _refusal = common.alive(ids[first])
            target, _refusal = common.alive(ids[second])
            if sender is None or target is None:
                raise GraphError(texts.text('graph_node_gone', name=first if sender is None else second))
            await edges.connect(sender, target, text, edges.SEND)
        composition.write_graph(me_activity.id, created)       # до задач: узлы читают имена соседей отсюда
        for name, item in names.items():
            if not item.get('node') and item.get('task'):
                state.CTX.kernel_add_message_atomic(created[name], Message((TextChunk(str(item['task'])),),
                                                                           author=me_activity.id))
    except (GraphError, ValueError, common.RolesMissing):
        await _compensate(created)
        raise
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
    created = composition.read_graph(me_activity.id)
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
                # При восстановлении до записи результата корень снова прочитает итоговое письмо.
                return router.result(message, letter['text'])
            router.forward_outside(letter['text'], _targets_of_root(me_activity, created), message.id)
    finally:
        state.forget_node(me_activity.id)
        # Обвязка запишет результат после сообщений, которые пересылка принесёт при завершении узлов.
        await _dismantle(created)


async def _dismantle(created):
    for activity_id in created.values():
        if state.CTX.kernel_activity_exists_atomic(activity_id):
            try:
                await state.CTX.kernel_delete_activity_async(activity_id)
            except ActivityNotFoundError:
                continue                                    # ушла сама между проверкой и сносом


async def static_graph(graph, task=None):
    """Граф в своей комнате: корень — `graph_io` с тем же описанием; ответ тула — сразу «запущен», ответ графа
    приезжает вызвавшему эскалацией, когда комната умрёт."""
    ctx = state.CTX
    me_activity = common.me()
    try:
        description.parse(graph)        # негодное описание — отказ сразу, а не письмом из комнаты потом
    except GraphError as error:
        return texts.text('refused', reason=texts.text('graph_failed', reason=error))
    arguments = (('graph', graph),) + ((('task', task),) if task else ())
    room_id = ctx.kernel_create_tool_room_atomic(me_activity.id, ToolLaunchParams(GRAPH_IO, arguments,
                                                                                  id_tail=ROOT_TAIL))
    return texts.text('graph_started', room=room_id.value)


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
            'переменными message, sender и addresses (имя узла → id, корень — self), ответ — первой строкой id '
            'адресата (addresses["имя"]), дальше текст, либо одна строка — ответ отправителю.')
NODES_EN = ('Nodes: an agent (role — a role, prompt — an own prompt, task — a task); script_node_python_simple — Python '
            'for calculations and text parsing; script_node_python — Python with packages from the catalogue, without '
            'access to the machine; script_node_python_full — real Python, full access to the machine. A program node '
            'gets the letter as variables message, sender and addresses (node name → id, the root is self); the '
            'answer — the addressee id on the first line (addresses["name"]), then the text, or one line — the '
            'answer to the sender.')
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
    description={'ru': _lod('Создать в отдельной комнате граф — команду агентов, которые передают работу друг другу по '
                            'заданным связям (узлы-программы им помогают), — и запустить его в фоне. Не меньше двух '
                            'узлов, хотя бы один агент; запустить скрипт — run_python, одна задача — create_agent. '
                            'У каждого узла строго свои адресаты. Тул отвечает сразу «граф запущен» — работай дальше; ответ '
                            'графа (то, что узел напишет самому графу, {{{self}}}) придёт отдельным сообщением, '
                            'когда граф закончит. run_in_background не нужен.', NODES_RU, FORMAT_RU),
                 'en': _lod('Create a graph in a separate room — a team of agents passing work to each other over set '
                            'links (program nodes help them) — and run it in the background. At least two nodes, at '
                            'least one agent; to run a script use run_python, for one task create_agent. Each node has '
                            'strictly its own addressees. The tool answers at once «the graph is started» — '
                            'keep working; the answer of the graph (what a node writes to the graph itself, {{{self}}}) '
                            'comes as a separate message when the graph finishes. No run_in_background needed.',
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
