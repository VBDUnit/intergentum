# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа `mcpwire` (ТЗ модуля §3, §5): сообщения JSON-RPC 2.0 в смысле MCP, строгий JSON, кадрирование порциями
(строки stdio, SSE, тело HTTP), договор версий, сессия клиента (запросы по id, отмена, ответы на запросы сервера),
блоки содержимого и base64, подмножество JSON Schema и перевод аргументов, fuzz разбора. Код либы — из копии модуля,
загруженной стендом (навык `modules` §15а: один модуль — одна папка на процесс)."""
import importlib
import json
import random

from tests.stand.mcp_tools._support import McpStandCase


class McpwireTest(McpStandCase):
    SERVERS = {}
    WAIT_FOR = ()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.wire = importlib.import_module('modules.mcp_tools.lib.mcpwire')

    # --- сообщения ---

    async def test_messages_round_trip(self):
        rpc = self.wire.jsonrpc
        for obj in ({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                    {'jsonrpc': '2.0', 'id': 'a', 'method': 'x', 'params': {'k': [1, None]}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                    {'jsonrpc': '2.0', 'id': 7, 'result': {}},
                    {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'bad'}},
                    {'jsonrpc': '2.0', 'id': 2, 'error': {'code': -32601, 'message': 'no', 'data': {'m': 'x'}}}):
            with self.subTest(obj=obj):
                message = rpc.message_from_obj(obj)
                self.assertEqual(message.to_obj(), obj)
                self.assertEqual(json.loads(message.encode()), obj)
        self.assertEqual(rpc.Request(1, 'привет').encode(), '{"jsonrpc":"2.0","id":1,"method":"привет"}'.encode())

    async def test_invalid_messages(self):
        rpc = self.wire.jsonrpc
        cases = ({'jsonrpc': '1.0', 'id': 1, 'method': 'x'}, {'jsonrpc': '2.0', 'id': None, 'method': 'x'},
                 {'jsonrpc': '2.0', 'id': True, 'method': 'x'}, {'jsonrpc': '2.0', 'id': 1, 'method': ''},
                 {'jsonrpc': '2.0', 'id': 1}, {'jsonrpc': '2.0', 'id': None, 'result': {}},
                 {'jsonrpc': '2.0', 'id': 1, 'result': 1, 'error': {'code': 1, 'message': ''}},
                 {'jsonrpc': '2.0', 'id': 1, 'error': {'code': 'x'}}, [], 'x')
        for obj in cases:
            with self.subTest(obj=obj), self.assertRaises(self.wire.MessageError):
                rpc.message_from_obj(obj)
        with self.assertRaises(self.wire.MessageError) as caught:
            rpc.message_from_obj({'jsonrpc': '2.0', 'id': 1, 'method': 'x', 'params': [1]})
        self.assertEqual(caught.exception.code, -32602)
        for text in (b'{"a": NaN}', b'{"a": 1} x', b'\xff', b'[' * 200 + b']' * 200):
            with self.subTest(text=text[:20]), self.assertRaises(self.wire.MessageError) as caught:
                rpc.decode_json(text)
            self.assertEqual(caught.exception.code, -32700)
        with self.assertRaises(self.wire.MessageError):
            rpc.encode_json({'x': float('nan')})

    async def test_batches_only_where_the_version_allows(self):
        rpc = self.wire.jsonrpc
        batch = b'[{"jsonrpc":"2.0","method":"a"},{"jsonrpc":"2.0","id":1,"result":{}}]'
        self.assertEqual(len(rpc.decode_messages(batch)), 2)
        with self.assertRaises(self.wire.MessageError):
            rpc.decode_messages(batch, batches=False)
        with self.assertRaises(self.wire.MessageError):
            rpc.decode_messages(b'[]')

    # --- кадрирование ---

    async def test_line_framer_any_cut(self):
        framing = self.wire.framing
        lines = [b'{"jsonrpc":"2.0","id":1,"result":{"t":"\xd0\xbf\xd1\x80"}}', b'',
                 b'{"jsonrpc":"2.0","method":"n"}\r', b'garbage', b'{"jsonrpc":"2.0","id":2,"result":{}}']
        stream = b'\n'.join(lines) + b'\n'
        for cut in range(len(stream) + 1):
            framer = framing.LineFramer()
            items = framer.feed(stream[:cut]) + framer.feed(stream[cut:])
            kinds = [type(item).__name__ for item in items]
            self.assertEqual(kinds, ['Response', 'Notification', 'BadFrame', 'Response'], cut)
            self.assertEqual(items[0].result, {'t': 'пр'})
            self.assertEqual(items[2].excerpt, b'garbage')
            self.assertEqual(framer.pending, 0)
        self.assertEqual(framing.LineFramer().encode(self.wire.jsonrpc.Notification('x')),
                         b'{"jsonrpc":"2.0","method":"x"}\n')

    async def test_line_framer_ceiling(self):
        framer = self.wire.framing.LineFramer(max_frame=50)
        items = framer.feed(b'{"x":"' + b'a' * 100)
        self.assertEqual(len(items), 1)
        self.assertIn('длиннее 50', items[0].reason)
        self.assertEqual(framer.feed(b'aaaa"}\n{"jsonrpc":"2.0","method":"ok"}\n')[0].method, 'ok',
                         'хвост длинной строки пропущен, следующая цела')
        long_line = self.wire.framing.LineFramer(max_frame=10).feed(b'0123456789ABC\n{"jsonrpc":"2.0","method":"m"}')
        self.assertEqual(len(long_line), 2, 'и законченная длинная строка, и незаконченный длинный хвост')

    async def test_sse_framer(self):
        framing = self.wire.framing
        stream = (b': comment\r\nevent: endpoint\r\ndata: /messages?s=1\r\n\r\nid: 7\nretry: 3000\n'
                  b'data: {"jsonrpc":"2.0",\ndata: "method":"a"}\n\nevent: message\ndata:{"jsonrpc":"2.0","id":1,'
                  b'"result":{}}\r\r')
        for cut in range(len(stream) + 1):
            framer = framing.SseFramer()
            items = framer.feed(stream[:cut]) + framer.feed(stream[cut:])
            self.assertEqual([type(item).__name__ for item in items], ['SseEvent', 'Notification', 'Response'], cut)
            self.assertEqual((items[0].event, items[0].data), ('endpoint', '/messages?s=1'))
            self.assertEqual((framer.last_event_id, framer.retry), ('7', 3000))

    async def test_json_body_framer(self):
        framer = self.wire.framing.JsonBodyFramer(batches=True)
        framer.feed(b'[{"jsonrpc":"2.0","method":"a"},')
        framer.feed(b'{"jsonrpc":"2.0","method":"b"}]')
        self.assertEqual([m.method for m in framer.finish()], ['a', 'b'])
        self.assertEqual(framer.decode(b'  '), [])
        with self.assertRaises(self.wire.FramingError):
            self.wire.framing.JsonBodyFramer(max_frame=4).decode(b'{"a":1}')

    async def test_fuzz_framers_fail_diagnosably(self):
        framing = self.wire.framing
        generator = random.Random(20261026)
        alphabet = b'{}[]":,\n\r 0123456789abcdejnrsotu\\\xd0\xbf\xff'
        for _ in range(2000):
            data = bytes(generator.choice(alphabet) for _ in range(generator.randint(0, 80)))
            for framer in (framing.LineFramer(max_frame=64), framing.JsonBodyFramer(), framing.SseFramer()):
                try:
                    for item in framer.feed(data):
                        self.assertIsInstance(item, (self.wire.jsonrpc.JsonRpcMessage, framing.BadFrame,
                                                     framing.SseEvent))
                    if isinstance(framer, framing.JsonBodyFramer):
                        framer.finish()
                except self.wire.McpWireError:
                    pass                    # отказ — диагностируемый: класс либы, не что попало

    # --- версии и сессия ---

    async def test_versions(self):
        versions = self.wire.versions
        allowed = versions.preferred(['2025-06-18', '2024-11-05'])
        self.assertEqual(versions.accept('2024-11-05', allowed).date, '2024-11-05')
        with self.assertRaises(self.wire.VersionError):
            versions.accept('2025-03-26', allowed)
        with self.assertRaises(self.wire.VersionError):
            versions.preferred(['2099-01-01'])
        self.assertTrue(versions.known('2025-03-26').batches)
        self.assertFalse(versions.known('2025-06-18').batches)
        self.assertTrue(versions.known('2025-06-18').structured_output)
        self.assertFalse(versions.known('2024-11-05').audio)

    async def test_client_session(self):
        session_module, rpc = self.wire.session, self.wire.jsonrpc
        session = session_module.ClientSession(versions=self.wire.versions.preferred(['2025-06-18', '2025-03-26']))
        with self.assertRaises(self.wire.SessionError):
            session.request('tools/list')
        message, call = session.initialize({'name': 'c', 'version': '1'}, session_module.client_capabilities(
            roots=True, sampling=True))
        self.assertEqual(message.params['protocolVersion'], '2025-06-18')
        self.assertEqual(message.params['capabilities'], {'roots': {}, 'sampling': {}})
        event = session.receive(rpc.Response(call.id, {'protocolVersion': '2025-03-26', 'capabilities': {
            'tools': {'listChanged': True}}, 'serverInfo': {'name': 's', 'version': '9'}, 'instructions': 'be nice'}))
        self.assertIsInstance(event, session_module.Reply)
        info, initialized = session.complete_initialize()
        self.assertEqual((info.version.date, info.name, info.server_version, info.instructions),
                         ('2025-03-26', 's', '9', 'be nice'))
        self.assertTrue(info.supports('tools', 'listChanged'))
        self.assertFalse(info.supports('resources'))
        self.assertEqual(initialized.method, 'notifications/initialized')
        first, call1 = session.request('tools/list')
        second, call2 = session.request('tools/call', {'name': 'x'})
        self.assertNotEqual(call1.id, call2.id)
        notice = session.cancel(call2, 'тайм-аут')
        self.assertEqual(notice.params, {'requestId': call2.id, 'reason': 'тайм-аут'})
        self.assertIsNone(session.cancel(call2), 'повторная отмена — ничего')
        self.assertIsInstance(session.receive(rpc.Response(call2.id, {})), session_module.StrayReply)
        session.receive(rpc.ErrorResponse(call1.id, -32601, 'nope'))
        with self.assertRaises(self.wire.RemoteError) as caught:
            call1.result()
        self.assertEqual(caught.exception.code, -32601)
        incoming = session.receive(rpc.Request('s1', 'sampling/createMessage', {}))
        self.assertIsInstance(incoming, session_module.PeerRequest)
        cancelled = session.receive(rpc.Notification('notifications/cancelled', {'requestId': 's1'}))
        self.assertTrue(cancelled.known)
        self.assertIsNone(session.answer(incoming.request, {}), 'на отменённое не отвечают')
        ping = session.receive(rpc.Request(5, 'ping')).request
        self.assertEqual(session.answer(ping, {}).to_obj(), {'jsonrpc': '2.0', 'id': 5, 'result': {}})
        unknown = session.receive(rpc.Request(6, 'x/y')).request
        self.assertEqual(session.unknown_method(unknown).code, -32601)
        _, call3 = session.request('tools/list')
        self.assertEqual(session.fail_all('упал'), (call3,))
        with self.assertRaises(self.wire.SessionError):
            call3.result()

    async def test_session_limits_and_version_refusal(self):
        session_module = self.wire.session
        session = session_module.ClientSession(versions=self.wire.versions.preferred(['2025-06-18']), max_pending=2)
        _, call = session.initialize({'name': 'c', 'version': '1'}, {})
        session.receive(self.wire.jsonrpc.Response(call.id, {'protocolVersion': '2024-11-05', 'capabilities': {}}))
        with self.assertRaises(self.wire.VersionError):
            session.complete_initialize()
        session = session_module.ClientSession(versions=self.wire.versions.preferred(['2025-06-18']), max_pending=1)
        session.initialize({'name': 'c', 'version': '1'}, {})
        with self.assertRaises(self.wire.SessionError):
            session.request('ping')

    # --- содержимое и тулы ---

    async def test_content_blocks(self):
        content = self.wire.content
        blocks = content.blocks_from_list([
            {'type': 'text', 'text': 'a', 'annotations': {'audience': ['user']}},
            {'type': 'image', 'data': 'aGk=', 'mimeType': 'image/png'},
            {'type': 'audio', 'data': 'aGk=', 'mimeType': 'audio/wav'},
            {'type': 'resource', 'resource': {'uri': 'file:///a', 'text': 't'}},
            {'type': 'resource', 'resource': {'uri': 'file:///b', 'blob': 'aGk=', 'mimeType': 'x/y'}},
            {'type': 'resource_link', 'uri': 'file:///c', 'name': 'c', 'size': 3},
            {'type': 'hologram'}, {'type': 'text'}, 'x'])
        names = [type(block).__name__ for block in blocks]
        self.assertEqual(names, ['Text', 'Image', 'Audio', 'EmbeddedResource', 'EmbeddedResource', 'ResourceLink',
                                 'Unknown', 'Unknown', 'Unknown'])
        self.assertEqual(blocks[0].to_obj(), {'type': 'text', 'text': 'a', 'annotations': {'audience': ['user']}})
        self.assertEqual(content.decode_base64(blocks[1].data), b'hi')
        self.assertEqual(content.decode_base64('aGVs\nbG8=\n'), b'hello')
        self.assertEqual(content.decoded_size('aGVsbG8='), 5)
        with self.assertRaises(self.wire.McpWireError):
            content.decode_base64('a*b=')
        self.assertIn('text', blocks[7].reason)

    async def test_tools_pages_and_results(self):
        tools = self.wire.tools
        page, cursor = tools.tools_page({'tools': [{'name': 'a', 'inputSchema': {'type': 'object'},
                                                    'annotations': {'readOnlyHint': True}}], 'nextCursor': 'c2'})
        self.assertEqual((page[0].name, page[0].hint('readOnlyHint'), page[0].hint('destructiveHint'), cursor),
                         ('a', True, None, 'c2'))
        with self.assertRaises(self.wire.McpWireError):
            tools.tools_page({'tools': [{'name': ''}]})
        result = tools.CallResult.from_obj({'content': [{'type': 'text', 'text': 'x'}], 'structuredContent': {'a': 1},
                                            'isError': True})
        self.assertEqual((result.structured, result.is_error), ({'a': 1}, True))
        self.assertEqual(tools.call_params('t', {'a': 1}, progress_token='p'),
                         {'name': 't', 'arguments': {'a': 1}, '_meta': {'progressToken': 'p'}})
        progress = tools.Progress.from_params({'progressToken': 'p', 'progress': 3, 'total': 10, 'message': 'm'})
        self.assertEqual((progress.progress, progress.total, progress.message), (3, 10, 'm'))
        named, _ = tools.named_page({'resources': [{'uri': 'file:///x'}, {'name': 'n'}, 7]}, 'resources')
        self.assertEqual([item['name'] for item in named], ['file:///x', 'n'])

    # --- схемы ---

    async def test_schema_validation(self):
        schema = self.wire.schema
        spec = {'type': 'object', 'required': ['n'], 'additionalProperties': False, 'properties': {
            'n': {'type': 'integer', 'minimum': 1, 'exclusiveMaximum': 10, 'multipleOf': 2},
            's': {'type': 'string', 'minLength': 2, 'pattern': '^a'},
            'e': {'enum': ['x', 1]}, 'c': {'const': True},
            'l': {'type': 'array', 'prefixItems': [{'type': 'string'}], 'items': {'type': 'number'}, 'uniqueItems': True},
            'u': {'anyOf': [{'type': 'null'}, {'$ref': '#/$defs/pos'}]},
            'o': {'oneOf': [{'type': 'integer'}, {'type': 'number'}]}, 'x': {'not': {'type': 'string'}}},
            '$defs': {'pos': {'type': 'number', 'minimum': 0}}}
        ok = schema.validate({'n': 4, 's': 'ab', 'e': 1, 'c': True, 'l': ['a', 1, 2.5], 'u': None, 'o': 1.5, 'x': 1},
                             spec)
        self.assertEqual(ok.issues, [])
        self.assertEqual([(p.path, p.pattern, p.text) for p in ok.patterns], [('/s', '^a', 'ab')])
        bad = schema.validate({'n': 10, 's': 'b', 'e': True, 'c': 1, 'l': [1, 1, 1], 'u': -1, 'o': 2, 'x': 's',
                               'z': 0}, spec)
        paths = sorted(issue.path for issue in bad.issues)
        self.assertEqual(paths, ['/c', '/e', '/l/0', '/l/1', '/n', '/o', '/s', '/u', '/x', '/z'])
        self.assertIn('нет обязательного', str(schema.validate({}, spec).issues[0]))
        self.assertTrue(schema.validate(5, {'type': 'number', 'maximum': 3, 'exclusiveMaximum': True}).issues,
                        'булева форма черновика 04')
        self.assertEqual(schema.validate(1.0, {'type': 'integer'}).issues, [], '1.0 — целое')
        for broken in ({'type': 'nope'}, {'$ref': 'http://x'}, {'$ref': '#/nowhere'}, {'minLength': -1},
                       {'anyOf': []}, 5):
            with self.subTest(schema=broken), self.assertRaises(self.wire.SchemaError):
                schema.validate('s', broken)
        with self.assertRaises(self.wire.SchemaError):
            schema.validate(1, {'$ref': '#'})

    async def test_arguments_and_coercion(self):
        schema = self.wire.schema
        input_schema = {'type': 'object', 'required': ['path'], 'properties': {
            'path': {'type': 'string', 'description': 'File path'},
            'data': {'type': 'string', 'contentEncoding': 'base64', 'contentMediaType': 'image/png'},
            'files': {'type': 'array', 'items': {'type': 'string', 'contentEncoding': 'base64'}},
            'ref': {'$ref': '#/$defs/n', 'description': 'own'}}, '$defs': {'n': {'type': 'integer'}}}
        specs = {spec.name: spec for spec in schema.arguments(input_schema)}
        self.assertEqual(list(specs), ['path', 'data', 'files', 'ref'])
        self.assertTrue(specs['path'].required)
        self.assertEqual((specs['data'].binary, specs['data'].multiple, specs['data'].media_type),
                         (True, False, 'image/png'))
        self.assertEqual((specs['files'].binary, specs['files'].multiple), (True, True))
        self.assertEqual(specs['ref'].description, 'own')
        with self.assertRaises(self.wire.SchemaError):
            schema.arguments({'type': 'array'})
        coerce = schema.coerce
        self.assertEqual(coerce('a', ' 5 ', {'type': 'integer'}), 5)
        self.assertEqual(coerce('a', '{"k": [1]}', {'type': 'object'}), {'k': [1]})
        self.assertEqual(coerce('a', '5', {'type': 'string'}), '5', 'строка — как есть')
        self.assertEqual(coerce('a', 'true', {'type': ['boolean', 'string']}), True)
        self.assertEqual(coerce('a', 'hello', {'type': ['integer', 'string']}), 'hello')
        self.assertEqual(coerce('a', 'null', {'anyOf': [{'type': 'string'}, {'type': 'null'}]}), None)
        self.assertEqual(coerce('a', '7', {'$ref': '#/$defs/n'}, root=input_schema), 7)
        self.assertEqual(coerce('a', 'x', {}), 'x', 'схема без типа — что разобралось, иначе строка')
        self.assertEqual(coerce('a', '[1]', {}), [1])
        for text, kind in (('seven', {'type': 'integer'}), ('"x"', {'type': 'number'}), ('1', {'enum': [True]})):
            with self.subTest(text=text), self.assertRaises(self.wire.ArgumentError):
                coerce('a', text, kind)


class OAuthWireTest(McpStandCase):
    """`mcpwire.oauth`: процент-кодирование, вызов `WWW-Authenticate`, адреса метаданных, разбор ответов, PKCE
    (эталон RFC 7636 приложение B), формы обмена и обновления."""
    SERVERS = {}
    WAIT_FOR = ()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.oauth = importlib.import_module('modules.mcp_tools.lib.mcpwire.oauth')

    async def test_forms_and_quoting(self):
        oauth = self.oauth
        self.assertEqual(oauth.quote('a b/ж~'), 'a%20b%2F%D0%B6~')
        fields = {'redirect_uri': 'http://127.0.0.1:1/callback?x=1&y', 'текст': 'да нет+', 'пусто': ''}
        self.assertEqual(oauth.decode_form(oauth.encode_form(fields)), fields)
        self.assertEqual(oauth.decode_form('a=1+2&b=%zz&c'), {'a': '1 2', 'b': '%zz', 'c': ''})
        self.assertEqual(oauth.encode_form((('a', 1), ('b', None))), 'a=1')
        self.assertEqual(oauth.parse_callback('/callback?code=c%2B1&state=s#frag'), ('/callback', {'code': 'c+1',
                                                                                                   'state': 's'}))

    async def test_challenge(self):
        parse = self.oauth.parse_challenge
        self.assertEqual(parse('Bearer resource_metadata="https://a/x", scope="r w", error=invalid_token'),
                         {'resource_metadata': 'https://a/x', 'scope': 'r w', 'error': 'invalid_token'})
        self.assertEqual(parse('Bearer realm="a\\"b"'), {'realm': 'a"b'})
        self.assertEqual(parse('Basic realm="x"'), {})
        self.assertEqual(parse(None), {})

    async def test_metadata_addresses(self):
        oauth = self.oauth
        self.assertEqual(oauth.resource_candidates('https://h:1/mcp/', 'https://h:1/meta'),
                         ['https://h:1/meta', 'https://h:1/.well-known/oauth-protected-resource/mcp',
                          'https://h:1/.well-known/oauth-protected-resource'])
        self.assertEqual(oauth.resource_candidates('https://h'), ['https://h/.well-known/oauth-protected-resource'])
        self.assertEqual(oauth.metadata_candidates('https://as/tenant'),
                         ['https://as/.well-known/oauth-authorization-server/tenant',
                          'https://as/.well-known/openid-configuration/tenant',
                          'https://as/tenant/.well-known/openid-configuration'])
        self.assertEqual(oauth.metadata_candidates('https://as'),
                         ['https://as/.well-known/oauth-authorization-server',
                          'https://as/.well-known/openid-configuration'])
        self.assertEqual(oauth.canonical_resource('HTTPS://Host:8/mcp/#x'), 'https://host:8/mcp')

    async def test_answers(self):
        oauth = self.oauth
        self.assertEqual(oauth.resource_metadata(b'{"resource":"https://h/mcp","authorization_servers":["https://as"],'
                                                 b'"scopes_supported":["a","b"]}', 'https://h/mcp/'),
                         (('https://as',), ('a', 'b')))
        for body in (b'{"resource":"https://other/mcp","authorization_servers":["https://as"]}',
                     b'{"authorization_servers":[]}', b'[]', b'not json'):
            with self.subTest(body=body), self.assertRaises(oauth.OAuthError):
                oauth.resource_metadata(body, 'https://h/mcp')
        meta = b'{"authorization_endpoint":"https://as/a","token_endpoint":"https://as/t"}'
        self.assertEqual(oauth.server_metadata(meta)['token_endpoint'], 'https://as/t')
        with self.assertRaises(oauth.OAuthError):
            oauth.server_metadata(b'{"authorization_endpoint":"a","token_endpoint":"t",'
                                  b'"code_challenge_methods_supported":["plain"]}')
        self.assertEqual(oauth.token_response(b'{"access_token":"x","token_type":"bearer","refresh_token":"r"}'),
                         {'access_token': 'x', 'refresh_token': 'r'})
        with self.assertRaises(oauth.OAuthError) as caught:
            oauth.token_response(b'{"error":"invalid_grant","error_description":"old"}')
        self.assertEqual(caught.exception.error, 'invalid_grant')
        with self.assertRaises(oauth.OAuthError):
            oauth.token_response(b'{"access_token":"x","token_type":"mac"}')
        self.assertEqual(oauth.registration_response(b'{"client_id":"c","client_secret":"s"}'),
                         {'client_id': 'c', 'client_secret': 's', 'auth_method': 'client_secret_basic'})

    async def test_pkce_and_requests(self):
        oauth = self.oauth
        self.assertEqual(oauth.pkce_challenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'),
                         'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM')
        url = oauth.authorization_url('https://as/a?p=1', 'cid', 'http://127.0.0.1:9/callback', 'ch', 'st',
                                      'https://h/mcp', 'r w')
        self.assertTrue(url.startswith('https://as/a?p=1&response_type=code&client_id=cid'))
        self.assertIn('code_challenge_method=S256', url)
        self.assertIn('resource=https%3A%2F%2Fh%2Fmcp', url)
        self.assertIn('scope=r%20w', url)
        headers, body = oauth.code_request({'client_id': 'cid', 'auth_method': 'none'}, 'code', 'http://r', 'v',
                                           'https://h/mcp')
        self.assertEqual(oauth.decode_form(body.decode()), {'grant_type': 'authorization_code', 'code': 'code',
                                                             'redirect_uri': 'http://r', 'code_verifier': 'v',
                                                             'resource': 'https://h/mcp', 'client_id': 'cid'})
        headers, body = oauth.refresh_request({'client_id': 'cid', 'client_secret': 's',
                                               'auth_method': 'client_secret_basic'}, 'rt', 'https://h/mcp')
        self.assertEqual(headers['Authorization'], 'Basic Y2lkOnM=')
        self.assertNotIn('client_id', oauth.decode_form(body.decode()))
        registration = json.loads(oauth.registration_request('имя', 'http://r'))
        self.assertEqual((registration['redirect_uris'], registration['token_endpoint_auth_method']), (['http://r'],
                                                                                                        'none'))
