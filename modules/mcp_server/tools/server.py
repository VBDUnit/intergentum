# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Долгоживущее исполнение launch_mcp_server."""

from kernel.acts.errors import ActNotRegisteredError, ActRefusedError, ActVetoedError
from kernel.tools import ToolArgument, ToolFailedError
from sync import AsyncManualResetEvent

from modules.mcp_server import config, feed, http, protocol, state
from modules.mcp_server.lib.mcpwire import errors, jsonrpc
from modules.mcp_server.public import stdio


class Server:
    def __init__(self, owner, export, *, use_stdio):
        self.owner = owner
        self.export = export
        self.feed = feed.Feed(owner)
        self.sessions = {None: protocol.Session(self)} if use_stdio else {}
        self.jobs = {}
        self.closed = AsyncManualResetEvent('остановка MCP')
        self.stopped = AsyncManualResetEvent('транспорт MCP закрыт')

    def catalog(self):
        ctx = state.CTX
        if not config.has_door('recognizer', 'recognizer_list_allowed_tools', config.FUNCTION_ATOMIC, '(activity_id)'):
            raise feed.CallError('The tool recognizer is unavailable')
        allowed = set(ctx.kernel_call_module_function_atomic('recognizer', 'recognizer_list_allowed_tools', self.owner))
        tools = tuple(found[0] for name in self.export.names if name in allowed
                      if (found := ctx.kernel_find_tool_atomic(name)) is not None and not found[0].wraps_next_call)
        function = 'recognizer_tool_presentations'
        if not config.has_door('recognizer', function, config.FUNCTION_NON_ATOMIC,
                               '(activity_id, names, *, external=False)'):
            raise feed.CallError('Tool descriptions are unavailable')
        items = ctx.kernel_call_module_function_non_atomic('recognizer', function, self.owner,
                                                           tuple(tool.name for tool in tools), external=True)
        return tuple((tool, items[tool.name]) for tool in tools if tool.name in items)

    def exported_tool(self, name):
        return next((entry for entry in self.catalog() if entry[0].name == name), None)

    def spawn(self, fn, *args):
        key = object()
        self.jobs[key] = state.CTX.kernel_spawn_task_non_atomic(self._job, key, fn, args, name='MCP request')

    async def _job(self, key, fn, args):
        try:
            await fn(*args)
        finally:
            self.jobs.pop(key, None)

    async def stdio_request(self, data):
        reply = await self.sessions[None].process(data)
        if reply is not None and state.CTX.kernel_activity_exists_atomic(self.owner):
            stdio.emit(self.owner, reply)

    async def cancel(self, reason, *, reply):
        for session in tuple(self.sessions.values()):
            await session.cancel_all(reason, reply=reply)

    async def close(self):
        self.closed.set()
        await self.cancel('Server stopped', reply=False)
        for handle in tuple(self.jobs.values()):
            handle.cancel()


async def _start(transport, tools, bind=None, port=None, prompts=None, resources=None, *, restored=False):
    ctx = state.CTX
    owner = ctx.kernel_get_current_activity_atomic().id
    use_stdio = transport == 'stdio'
    if use_stdio:
        launch = ctx.kernel_get_launch_configuration_atomic()
        if launch is not None and launch.stdio_protocol != 'text':
            return 'stdio requires the text protocol.'
        if owner != config.main_root() or state.OVERRIDE is None or not ctx.kernel_has_stdio_handle_atomic():
            return 'stdio requires the main room root and the bootstrap text projection.'
    elif transport != 'shttp':
        return 'transport must be stdio or shttp.'
    try:
        network = None if use_stdio else await config.configure_network(bind, port)
        export = await config.configure_export(owner, tools, prompts, resources, restored)
    except ValueError as error:
        return str(error)
    if restored and not use_stdio:
        found, previous = state.SERVERS.try_get(owner)
        if found:
            await previous.stopped.wait(lambda: ctx.is_alive)
    server = Server(owner, export, use_stdio=use_stdio)
    state.SERVERS.set(owner, server)
    try:
        if use_stdio:
            previous = state.RESTORE_STDIO.exchange(None)
            if restored and previous is not None:
                session = server.sessions[None]
                session.version, session.ready, interrupted = previous
                for identifier in interrupted:
                    stdio.emit(owner, jsonrpc.ErrorResponse(
                        identifier, errors.INTERNAL_ERROR, 'Request interrupted by snapshot loading').encode())
            state.STDIO_READY.set()
            await server.closed.wait(lambda: ctx.is_alive)
        else:
            await http.Http(server, *network).run()
    except (OSError, ActNotRegisteredError, ActRefusedError, ActVetoedError) as error:
        raise ToolFailedError('mcp_server.listen_failed', str(error)) from None
    finally:
        found, current = state.SERVERS.try_get(owner)
        if found and current is server:
            state.SERVERS.try_remove(owner)
            if use_stdio:
                state.STDIO_READY.clear()
        try:
            await server.close()
        finally:
            server.stopped.set()
    return 'MCP server stopped.'


async def launch_mcp_server(transport, tools, bind=None, port=None, prompts=None, resources=None):
    return await _start(transport, tools, bind, port, prompts, resources)


def resume(arguments):
    async def restored():
        return await _start(**arguments, restored=True)
    return restored


def _argument(name, ru, en, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


DESCRIPTOR = dict(
    name=config.NAME,
    body=launch_mcp_server,
    description={'ru': 'Опубликовать выбранные тулы через MCP до остановки.',
                 'en': 'Serve selected tools over MCP until stopped.'},
    arguments=(
        _argument('transport', 'Канал stdio или shttp', 'Transport: stdio or shttp'),
        _argument('tools', 'YAML-список прав в формате роли', 'YAML list of tool rights in role format'),
        _argument('bind', 'IP-адрес слушателя', 'Listener IP address', True),
        _argument('port', 'Порт HTTP', 'HTTP port', True),
        _argument('prompts', 'YAML-словарь промптов', 'YAML prompt map', True),
        _argument('resources', 'YAML-словарь ресурсов', 'YAML resource map', True)),
    default_timeout=0, external=True, group='mcp_server', meta={'only_direct_resolution': True},
)
