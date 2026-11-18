# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция bootstrap: протокольные строки не становятся содержимым ленты."""

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC

from modules.mcp_server import config, state


def root():
    ctx = state.CTX
    identifier = config.main_root()
    activity = ctx.kernel_find_activity_atomic(identifier) if identifier is not None else None
    if (activity is not None and getattr(activity, 'tool_name', None) == config.NAME
            and dict(activity.arguments).get('transport') == 'stdio'):
        return identifier
    return None


def send(message, base):
    if root() is None:
        return base.send_atomic(message)
    found, packet = state.PACKETS.try_remove(message.id)
    if found:
        return base.send_atomic(packet)
    return None


async def deliver(message, base):
    identifier = root()
    if identifier is None:
        return await base.deliver_async(message)
    found, server = state.SERVERS.try_get(identifier)
    if not found:
        # bootstrap может прочитать initialize одновременно со стартом тела.
        await state.STDIO_READY.wait(lambda: state.CTX.is_alive and root() == identifier)
        found, server = state.SERVERS.try_get(identifier)
    if found:
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))
        server.spawn(server.stdio_request, text.encode('utf-8'))
    return None


def emit(owner, data):
    signal = Message((), author=owner)
    packet = Message((TextChunk(data.decode('utf-8')),), author=owner)
    state.PACKETS.set(signal.id, packet)
    try:
        state.CTX.kernel_add_message_atomic(owner, signal)
    finally:
        state.PACKETS.try_remove(signal.id)
    state.CTX.kernel_remove_message_atomic(owner, signal.id)


def install(_payload):
    if config.has_door('bootstrap', 'override_stdio_integration', FUNCTION_ATOMIC, '(send=None, deliver=None)'):
        state.OVERRIDE = state.CTX.kernel_call_module_function_atomic(
            'bootstrap', 'override_stdio_integration', send=('mcp_server', 'send'), deliver=('mcp_server', 'deliver'))


FUNCTIONS = (('send', send, 'Отправить строку MCP через проекцию.', FUNCTION_ATOMIC),
             ('deliver', deliver, 'Принять строку MCP из проекции.', FUNCTION_ASYNC))
