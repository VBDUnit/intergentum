# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стартовый тул прогона. Даёт опору слабому праву и вызывает сервер из своей ленты."""

from kernel.entities.chunks import TextChunk
from kernel.activities import MESSAGE_ADDED_EVENTS, added_messages
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREA_GLOBAL
from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
from kernel.snapshots import CaptureSettings
from kernel.tools import ToolArgument
from sync import AsyncManualResetEvent

_CTX = None
_ROOT = None
_ECHO_RIGHT = None
_SUBSCRIPTIONS = ()
WORDS = {'ru': 'Тест MCP', 'en': 'MCP test'}


async def root(port, rights, export, bind='127.0.0.1', resources=None):
    global _ROOT, _ECHO_RIGHT
    ctx = _CTX
    owner = ctx.kernel_get_current_activity_atomic().id
    _ROOT = owner
    rules = ctx.kernel_parse_strict_yaml_non_atomic(rights)[0]
    messages = await ctx.kernel_call_module_function_async('roles', 'roles_build_rights', rules, strong=True)
    _ECHO_RIGHT = next((message.id for message in messages
                        if message.chunks_non_atomic()[0].text.startswith('tool: mcp_echo_attachment\n')), None)
    ctx.kernel_add_multi_messages_atomic(tuple((owner, message) for message in messages))
    arguments = [('transport', 'shttp'), ('tools', export), ('port', port), ('bind', bind)]
    if resources is not None:
        arguments.append(('resources', resources))
    text = ctx.kernel_generate_tool_call_text_atomic('launch_mcp_server', arguments)
    ctx.kernel_add_message_atomic(owner, Message((TextChunk(text),), author=owner))
    await AsyncManualResetEvent().wait(lambda: ctx.is_alive)


async def echo(picture):
    return (TextChunk('received'), *picture)


async def hold(marker):
    _CTX.kernel_add_message_atomic(_ROOT, Message((TextChunk(marker),), author=_ROOT))
    await AsyncManualResetEvent().wait(lambda: _CTX.is_alive)


async def reload_snapshot():
    ctx = _CTX
    capture = ctx.kernel_create_capture_context_atomic(CaptureSettings())
    try:
        frame = await capture.capture_frame_async()
    finally:
        ctx.kernel_release_capture_context_atomic(capture)
    materialized = await ctx.kernel_materialize_snapshot_async(frame)
    ctx.kernel_set_snapshot_long_atomic(materialized)


async def control(payload):
    for owner, message in added_messages(payload):
        if owner != _ROOT or message.author != ServiceAuthor.STDIN:
            continue
        command = message.chunks_non_atomic()[0].text.strip()
        if command == 'pause':
            _CTX.kernel_pause_world_atomic()
        elif command == 'resume':
            _CTX.kernel_resume_world_atomic()
        elif command == 'snapshot':
            await reload_snapshot()
        elif command == 'deny':
            denial = Message((TextChunk('tool: mcp_hold\ndeny: true'),), author=_ROOT)
            denial.meta.set(AREA_GLOBAL, 'type', 'tool')
            _CTX.kernel_add_message_atomic(_ROOT, denial)
        elif command == 'revoke':
            _CTX.kernel_remove_message_atomic(_ROOT, _ECHO_RIGHT)
        else:
            continue
        _CTX.kernel_add_message_atomic(_ROOT, Message((TextChunk(f'ack:{command}'),), author=_ROOT))


def pause_on_creation(payload):
    if payload.params.tool_name == 'mcp_hold' and dict(payload.params.arguments).get('marker') == 'pause-before-body':
        _CTX.kernel_pause_world_atomic()


def init(ctx):
    global _CTX, _SUBSCRIPTIONS
    _CTX = ctx
    ctx.kernel_register_tool_atomic(
        'mcp_test_host', root, WORDS,
        (ToolArgument('port', description=WORDS), ToolArgument('rights', description=WORDS),
         ToolArgument('export', description=WORDS), ToolArgument('bind', description=WORDS, optional=True),
         ToolArgument('resources', description=WORDS, optional=True)),
        default_timeout=0)
    description = dict(en='Echo. {{#lod}}Return a picture.{{#or}}Return.{{/lod}}\n# Internal\nInternal details',
                       ru='Эхо.')
    picture = dict(en='Picture. {{#lod}}Use base64.{{#or}}Data.{{/lod}}', ru='Изображение.')
    ctx.kernel_register_tool_non_atomic(
        'mcp_echo_attachment', echo, description, (ToolArgument('picture', 'chunks', picture),), default_timeout=10)
    ctx.kernel_register_tool_atomic('mcp_hold', hold, WORDS, (ToolArgument('marker', description=WORDS),),
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('mcp_reload', reload_snapshot, WORDS, default_timeout=10)
    _SUBSCRIPTIONS = tuple(ctx.kernel_subscribe_atomic(event, control, FORM_ASYNC_TASK) for event in MESSAGE_ADDED_EVENTS)
    _SUBSCRIPTIONS += (ctx.kernel_subscribe_atomic('after_kernel_create_tool_activity_atomic',
                                                  pause_on_creation, FORM_SYNC),)


def unload(ctx):
    for subscription in reversed(_SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    if tool_activity.tool_name == 'mcp_reload':
        return reload_snapshot
    if tool_activity.tool_name == 'mcp_hold':
        async def held():
            return await hold(dict(tool_activity.arguments)['marker'])
        return held

    async def keep_root():
        await AsyncManualResetEvent().wait(lambda: ctx.is_alive)
    return keep_root
