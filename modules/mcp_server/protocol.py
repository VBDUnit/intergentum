# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сеанс JSON-RPC и перевод методов MCP на ленту исполнения."""

from dataclasses import dataclass

from sync import ConcurrentDict

from modules.mcp_server import codec, feed, state
from modules.mcp_server.lib.mcpwire import errors, jsonrpc, versions


class ProtocolError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class Pending:
    pause_generation: int
    snapshot_generation: int
    child: object = None
    active: bool = True
    reason: str = ''
    reply: bool = True

    def interrupted(self):
        if self.snapshot_generation != state.SNAPSHOT_GENERATION.get():
            return 'Request interrupted by snapshot loading'
        if self.pause_generation != state.PAUSE_GENERATION.get():
            return 'World paused'
        return None


class Session:
    def __init__(self, server, *, http=False):
        self.server = server
        self.http = http
        self.version = None
        self.ready = False
        self.pending = ConcurrentDict('запросы сеанса MCP')

    async def cancel(self, identifier, reason, *, reply):
        if not isinstance(identifier, (str, int)) or isinstance(identifier, bool):
            return
        found, pending = self.pending.try_get(identifier)
        if found and pending.active:
            pending.reply = reply
            await self.server.feed.cancel(pending, reason)

    async def cancel_all(self, reason, *, reply):
        for identifier, _ in self.pending.snapshot():
            await self.cancel(identifier, reason, reply=reply)

    async def process(self, data):
        if len(data) > state.SETTINGS.limits.max_request_bytes:
            return jsonrpc.ErrorResponse(None, errors.INVALID_REQUEST, 'Request exceeds the configured limit').encode()
        identifier = None
        try:
            value = jsonrpc.decode_json(data)
            if isinstance(value, dict):
                candidate = value.get('id')
                if isinstance(candidate, str) or type(candidate) is int:
                    identifier = candidate
            message = jsonrpc.message_from_obj(value)
        except errors.MessageError as error:
            return jsonrpc.ErrorResponse(identifier, error.code, 'Invalid JSON-RPC message').encode()
        if isinstance(message, jsonrpc.Notification):
            await self._notification(message)
            return None
        if not isinstance(message, jsonrpc.Request):
            return None
        result = await self._request(message)
        if result is None:
            return None
        encoded = result.encode()
        if len(encoded) > state.SETTINGS.limits.max_response_bytes:
            return jsonrpc.ErrorResponse(identifier, errors.INTERNAL_ERROR, 'Response exceeds the configured limit').encode()
        return encoded

    async def _notification(self, message):
        if message.method == 'notifications/initialized' and self.version is not None:
            self.ready = True
        if message.method == 'notifications/cancelled':
            await self.cancel((message.params or {}).get('requestId'), 'Request cancelled', reply=False)

    async def _request(self, message):
        if self.pending.try_get(message.id)[0] or self.pending.size() >= state.SETTINGS.limits.max_pending:
            return jsonrpc.ErrorResponse(message.id, errors.INVALID_REQUEST, 'Duplicate or excess pending request')
        pending = Pending(state.PAUSE_GENERATION.get(), state.SNAPSHOT_GENERATION.get())
        self.pending.set(message.id, pending)
        try:
            result = await self._dispatch(message.method, message.params or {}, pending)
            if not pending.active:
                raise feed.CallError(pending.reason)
            if reason := pending.interrupted():
                raise feed.CallError(reason)
            return jsonrpc.Response(message.id, result)
        except ProtocolError as error:
            return jsonrpc.ErrorResponse(message.id, error.code, str(error))
        except feed.CallError as error:
            if not pending.reply or (not self.http and pending.snapshot_generation != state.SNAPSHOT_GENERATION.get()):
                return None
            if message.method == 'tools/call':
                return jsonrpc.Response(message.id, {'isError': True, 'content': [{'type': 'text', 'text': str(error)}]})
            return jsonrpc.ErrorResponse(message.id, errors.INTERNAL_ERROR, str(error))
        except ValueError:
            return jsonrpc.ErrorResponse(message.id, errors.INVALID_PARAMS, 'Unsupported or invalid parameters')
        finally:
            self.pending.try_remove(message.id)

    def _initialize(self, params):
        offered = params.get('protocolVersion')
        if self.version is not None or not isinstance(offered, str):
            raise ProtocolError(errors.INVALID_PARAMS, 'Invalid initialize request')
        version = versions.known(offered)
        if version is None or version.batches or (self.http and not version.streamable_http):
            version = next(reversed(versions.VERSIONS.values()))
        self.version = version
        identify = state.SETTINGS.protocol
        capabilities = {'tools': {}}
        if self.server.export.prompts:
            capabilities['prompts'] = {}
        if self.server.export.resources:
            capabilities['resources'] = {}
        return {'protocolVersion': version.date, 'capabilities': capabilities,
                'serverInfo': {'name': identify.name, 'version': identify.version}}

    async def _dispatch(self, method, params, pending):
        export = self.server.export
        ctx = state.CTX
        if method == 'initialize':
            return self._initialize(params)
        if method == 'ping':
            return {}
        if not self.ready:
            raise ProtocolError(errors.INVALID_REQUEST, 'Initialize the session first')
        if params.get('cursor') is not None:
            raise ProtocolError(errors.INVALID_PARAMS, 'Unknown page cursor')
        if method == 'tools/list':
            return {'tools': [{'name': tool.name, 'description': item['description'],
                               'inputSchema': codec.input_schema(tool, item['arguments'])}
                              for tool, item in self.server.catalog()]}
        if method == 'tools/call':
            name, arguments = params.get('name'), params.get('arguments', {})
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise ProtocolError(errors.INVALID_PARAMS, 'Expected a tool name and argument object')
            entry = self.server.exported_tool(name)
            if entry is None:
                raise ProtocolError(errors.INVALID_PARAMS, 'Tool is not available for export')
            tool, item = entry
            args, attachments = codec.native_arguments(tool, arguments, item['arguments'])
            chunks = await self.server.feed.invoke(pending, tool.name, args, attachments)
            return {'content': await codec.blocks(chunks, self.version)}
        if method == 'prompts/list':
            return {'prompts': [{'name': name} for name in export.prompts]}
        if method == 'prompts/get':
            name = params.get('name')
            if not isinstance(name, str) or name not in export.prompts:
                raise ProtocolError(errors.INVALID_PARAMS, 'Unknown prompt')
            text = await ctx.kernel_render_text_async(export.prompts[name])
            return {'messages': [{'role': 'user', 'content': {'type': 'text', 'text': text}}]}
        if method == 'resources/list':
            return {'resources': [{'uri': uri, 'name': uri} for uri in export.resources]}
        if method == 'resources/read':
            uri = params.get('uri')
            if not isinstance(uri, str) or uri not in export.resources:
                raise ProtocolError(errors.RESOURCE_NOT_FOUND, 'Unknown resource')
            value = export.resources[uri]
            if isinstance(value, str):
                contents = [{'uri': uri, 'text': await ctx.kernel_render_text_async(value), 'mimeType': 'text/plain'}]
            else:
                path = await ctx.kernel_render_text_async(value['path'])
                chunks = await self.server.feed.invoke(pending, 'read_binary_file', (('path', path),), ())
                blocks = await codec.blocks(chunks, self.version)
                contents = [_resource_block(uri, block) for block in blocks if block['type'] != 'text']
                if not contents:
                    raise feed.CallError('File resource returned no binary content')
            return {'contents': contents}
        raise ProtocolError(errors.METHOD_NOT_FOUND, 'Method not supported')


def _resource_block(uri, block):
    if block['type'] == 'resource':
        return dict(block['resource'], uri=uri)
    return {'uri': uri, 'mimeType': block['mimeType'], 'blob': block['data']}
