# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонный сервер MCP по stdio для стенда модуля `mcp_tools` — отдельный процесс на stdlib, без системы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**

Ключи запуска: `--version ДАТА` — какой версией отвечать на рукопожатие (по умолчанию — предложенной клиентом);
`--noise` — строка мусора в stdout до первого ответа; `--fail-init` — ответить ошибкой на `initialize`;
`--die-on-start` — написать в stderr и выйти сразу; `--many N` — ещё N простых тулов; `--log ПУТЬ` — журнал
полученных сообщений (строками JSON) для проверок стенда; `--no-extras` — без ресурсов и промптов; `--delay С` —
задержать ответ на рукопожатие; `--ignore-stdin-end` — не выходить по концу входа (проверка снятия деревом).
"""
import argparse
import base64
import json
import sys
import threading
import time

PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\x00' * 16).decode('ascii')

TOOLS = [
    {'name': 'echo', 'description': 'Echo the text back.',
     'inputSchema': {'type': 'object', 'properties': {'text': {'type': 'string', 'description': 'What to echo'}},
                     'required': ['text']},
     'annotations': {'readOnlyHint': True}},
    {'name': 'add', 'description': 'Add two integers.',
     'inputSchema': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer', 'minimum': 0}},
                     'required': ['a', 'b']}},
    {'name': 'fail', 'description': 'Brief.\r\n~~~md\r\n# Comment\r\n~~~\r\n````md\r\n# Data\r\n````\r\n{{/raw}}',
     'inputSchema': {'type': 'object', 'properties': {'message': {'type': 'string',
                                                                         'description': '{{name}} {{#lod}} {{/raw}}'}}}},
    {'name': 'crash', 'description': 'Kill the server.', 'inputSchema': {'type': 'object'}},
    {'name': 'slow', 'description': 'Sleep until cancelled or the time runs out.',
     'inputSchema': {'type': 'object', 'properties': {'seconds': {'type': 'number'}}, 'required': ['seconds']}},
    {'name': 'image', 'description': 'Return a tiny image.',
     'inputSchema': {'type': 'object', 'properties': {'mirror': {'type': 'boolean'}}}},
    {'name': 'get-weather', 'description': '',
     'inputSchema': {'type': 'object', 'properties': {'city-name': {'type': 'string'}, 'tool': {'type': 'string'}}}},
    {'name': 'mixed', 'description': 'Structured {{#lod}} {{/raw}} arguments.',
     'inputSchema': {'type': 'object', 'properties': {
         'items': {'type': 'array', 'items': {'type': 'integer'}}, 'flag': {'type': 'boolean'},
         'opts': {'$ref': '#/$defs/opts'}, 'mode': {'enum': ['fast', 'safe']}},
         '$defs': {'opts': {'type': 'object', 'properties': {'depth': {'type': 'integer'}}}}}},
    {'name': 'ask_client', 'description': 'Ping the client and an unknown method, report answers.',
     'inputSchema': {'type': 'object'}},
    {'name': 'weird', 'description': '# Title\n{{name}}\n```py\n# Next', 'inputSchema': {'type': 'object'}},
    {'name': 'progress', 'description': 'Report progress steps, then finish.',
     'inputSchema': {'type': 'object', 'properties': {'steps': {'type': 'integer'}}, 'required': ['steps']}},
    {'name': 'store', 'description': 'Store binary data.',
     'inputSchema': {'type': 'object', 'properties': {
         'data': {'type': 'string', 'contentEncoding': 'base64', 'contentMediaType': 'image/png'},
         'files': {'type': 'array', 'items': {'type': 'string', 'contentEncoding': 'base64'}}}}},
    {'name': 'stats', 'description': 'Structured answer.',
     'inputSchema': {'type': 'object', 'properties': {'broken': {'type': 'boolean'}, 'bare': {'type': 'boolean'}}},
     'outputSchema': {'type': 'object', 'properties': {'count': {'type': 'integer'}}, 'required': ['count']}},
    {'name': 'roots', 'description': 'Ask the client for its roots.', 'inputSchema': {'type': 'object'}},
    {'name': 'grow', 'description': 'Add a tool and tell the client.', 'inputSchema': {'type': 'object'}},
    {'name': 'shrink', 'description': 'Remove the added tool and tell the client.', 'inputSchema': {'type': 'object'}},
    {'name': 'links', 'description': 'Answer with links to resources.', 'inputSchema': {'type': 'object'}},
    {'name': 'log', 'description': 'Write log messages to the client, then finish.',
     'inputSchema': {'type': 'object', 'properties': {'count': {'type': 'integer'}, 'level': {'type': 'string'}}}},
    {'name': 'sample', 'description': 'Ask the client model a question.',
     'inputSchema': {'type': 'object', 'properties': {'question': {'type': 'string'}}, 'required': ['question']}},
]


class Server:
    def __init__(self, options):
        self.options = options
        self.lock = threading.Lock()
        self.cancelled = set()
        self.pending = {}
        self.tokens = {}
        self.next_id = 0
        self.log = open(options.log, 'a', encoding='utf-8') if options.log else None
        self.tools = list(TOOLS) + [{'name': f'extra_{i}', 'description': f'Extra tool {i}.',
                                     'inputSchema': {'type': 'object'}} for i in range(options.many)]

    def send(self, obj):
        with self.lock:
            sys.stdout.write(json.dumps(obj) + '\n')
            sys.stdout.flush()

    def record(self, obj):
        if self.log is not None:
            with self.lock:
                self.log.write(json.dumps(obj) + '\n')
                self.log.flush()

    def result(self, request_id, result):
        self.send({'jsonrpc': '2.0', 'id': request_id, 'result': result})

    def ask(self, method, params=None, wait=10):
        """Запрос клиенту из потока тула: ответ ждётся событием (читает главный поток)."""
        with self.lock:
            self.next_id += 1
            request_id = f's{self.next_id}'
            event = threading.Event()
            self.pending[request_id] = [event, None]
        message = {'jsonrpc': '2.0', 'id': request_id, 'method': method}
        if params is not None:
            message['params'] = params
        self.send(message)
        event.wait(wait)
        return self.pending.pop(request_id)[1]

    def call(self, request_id, name, args):
        if name == 'links':
            return {'content': [{'type': 'resource_link', 'uri': uri, 'name': uri.rpartition('/')[2]}
                                for uri in ('file:///readme', 'file:///photo.png', 'file:///missing')]}
        if name == 'log':
            for number in range(int(args.get('count', 1))):
                self.send({'jsonrpc': '2.0', 'method': 'notifications/message',
                           'params': {'level': args.get('level', 'warning'), 'logger': 'ref',
                                      'data': f'log line {number}'}})
            return {'content': [{'type': 'text', 'text': 'logged'}]}
        if name == 'echo':
            return {'content': [{'type': 'text', 'text': args.get('text', '')}]}
        if name == 'add':
            total = args['a'] + args['b']
            return {'content': [{'type': 'text', 'text': str(total)}], 'structuredContent': {'sum': total}}
        if name == 'fail':
            return {'content': [{'type': 'text', 'text': args.get('message', 'failed')}], 'isError': True}
        if name == 'crash':
            sys.stderr.write('boom: crash requested\n')
            sys.stderr.flush()
            sys.stdout.flush()
            import os
            os._exit(3)
        if name == 'slow':
            deadline = time.monotonic() + float(args['seconds'])
            while time.monotonic() < deadline:
                if request_id in self.cancelled:
                    sys.stderr.write(f'cancelled {request_id}\n')
                    sys.stderr.flush()
                    return None
                time.sleep(0.02)
            return {'content': [{'type': 'text', 'text': 'slept'}]}
        if name == 'image':
            content = [{'type': 'image', 'data': PNG, 'mimeType': 'image/png'}]
            if args.get('mirror'):
                return {'content': content, 'structuredContent': {'content': content}}
            return {'content': [{'type': 'text', 'text': 'here'}, *content]}
        if name == 'get-weather':
            return {'content': [{'type': 'text', 'text': f'weather in {args.get("city-name")} / {args.get("tool")}'}]}
        if name == 'mixed':
            return {'content': [{'type': 'text', 'text': json.dumps(args, sort_keys=True)}]}
        if name == 'ask_client':
            ping = self.ask('ping')
            other = self.ask('nosuch/method')
            return {'content': [{'type': 'text', 'text': json.dumps({'ping': ping, 'other': other}, sort_keys=True)}]}
        if name == 'progress':
            token = self.tokens.get(request_id)
            for step in range(1, int(args['steps']) + 1):
                self.send({'jsonrpc': '2.0', 'method': 'notifications/progress',
                           'params': {'progressToken': token, 'progress': step, 'total': int(args['steps']),
                                      'message': f'step {step}'}})
            self.send({'jsonrpc': '2.0', 'method': 'notifications/progress',
                       'params': {'progressToken': 'not-a-call-of-mine', 'progress': 1}})
            time.sleep(0.2)
            return {'content': [{'type': 'text', 'text': 'progressed'}]}
        if name == 'store':
            sizes = {}
            if 'data' in args:
                sizes['data'] = len(base64.b64decode(args['data']))
            if 'files' in args:
                sizes['files'] = [len(base64.b64decode(item)) for item in args['files']]
            return {'content': [{'type': 'text', 'text': json.dumps(sizes, sort_keys=True)}]}
        if name == 'stats':
            structured = {'count': 'many'} if args.get('broken') else {'count': 3}
            content = [] if args.get('bare') else [{'type': 'text', 'text': 'three'}]
            return {'content': content, 'structuredContent': structured}
        if name == 'roots':
            return {'content': [{'type': 'text', 'text': json.dumps(self.ask('roots/list'), sort_keys=True)}]}
        if name in ('grow', 'shrink'):
            with self.lock:
                if name == 'grow' and not any(tool['name'] == 'grown' for tool in self.tools):
                    self.tools.append({'name': 'grown', 'description': 'Added on the fly.',
                                       'inputSchema': {'type': 'object'}})
                    if self.options.change_mixed_schema:
                        mixed = next(tool for tool in self.tools if tool['name'] == 'mixed')
                        properties = mixed['inputSchema']['properties']
                        if 'flag' in properties:
                            properties['switchMode'] = properties.pop('flag')
                if name == 'shrink':
                    self.tools = [tool for tool in self.tools if tool['name'] != 'grown']
            self.send({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'})
            return {'content': [{'type': 'text', 'text': name}]}
        if name == 'grown':
            return {'content': [{'type': 'text', 'text': 'grown works'}]}
        if name == 'sample':
            answer = self.ask('sampling/createMessage', {
                'messages': [{'role': 'user', 'content': {'type': 'text', 'text': args['question']}}],
                'systemPrompt': 'Answer briefly.', 'maxTokens': 100}, wait=60)
            return {'content': [{'type': 'text', 'text': json.dumps(answer, sort_keys=True)}]}
        if name == 'weird':
            return {'content': [{'type': 'hologram', 'data': 'x'}]}
        if name.startswith('extra_'):
            return {'content': [{'type': 'text', 'text': name}]}
        raise KeyError(name)

    def run_tool(self, message):
        params = message.get('params') or {}
        self.tokens[message['id']] = (params.get('_meta') or {}).get('progressToken')
        try:
            result = self.call(message['id'], params.get('name'), params.get('arguments') or {})
        except KeyError as error:
            self.send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32602, 'message': f'unknown tool {error}'}})
            return
        if result is not None:
            self.result(message['id'], result)

    def handle(self, message):
        self.record(message)
        method = message.get('method')
        if method is None:
            entry = self.pending.get(message.get('id'))
            if entry is not None:
                entry[1] = message.get('result') if 'result' in message else {'error': message.get('error')}
                entry[0].set()
            return
        if 'id' not in message:
            if method == 'notifications/cancelled':
                self.cancelled.add((message.get('params') or {}).get('requestId'))
            return
        if method == 'initialize':
            time.sleep(self.options.delay)
            if self.options.fail_init:
                self.send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32603, 'message': 'init refused'}})
                return
            version = self.options.version or message['params']['protocolVersion']
            capabilities = {'tools': {'listChanged': True}}
            if not self.options.no_extras:
                capabilities.update({'resources': {}, 'prompts': {}, 'logging': {}})
            self.result(message['id'], {'protocolVersion': version, 'capabilities': capabilities,
                                        'serverInfo': {'name': 'reference', 'version': '1.2.3'}})
        elif method == 'tools/list':
            cursor = (message.get('params') or {}).get('cursor')
            start = int(cursor) if cursor else 0
            page = self.tools[start:start + 5]
            result = {'tools': page}
            if start + 5 < len(self.tools):
                result['nextCursor'] = str(start + 5)
            self.result(message['id'], result)
        elif method == 'resources/list':
            self.result(message['id'], {'resources': [{'uri': 'file:///readme', 'name': 'readme',
                                                       'description': 'The readme'}]})
        elif method == 'resources/read':
            uri = (message.get('params') or {}).get('uri')
            if uri == 'file:///readme':
                self.result(message['id'], {'contents': [{'uri': uri, 'mimeType': 'text/plain', 'text': 'read me'}]})
            elif uri == 'file:///photo.png':
                self.result(message['id'], {'contents': [{'uri': uri, 'mimeType': 'image/png', 'blob': PNG}]})
            else:
                self.send({'jsonrpc': '2.0', 'id': message['id'],
                           'error': {'code': -32002, 'message': 'resource not found'}})
        elif method == 'logging/setLevel':
            self.result(message['id'], {})
        elif method == 'prompts/list':
            self.result(message['id'], {'prompts': [{'name': 'review', 'description': 'Review code'}]})
        elif method == 'tools/call':
            threading.Thread(target=self.run_tool, args=(message,), daemon=True).start()
        elif method == 'ping':
            self.result(message['id'], {})
        else:
            self.send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32601, 'message': 'no such method'}})

    def serve(self):
        if self.options.die_on_start:
            sys.stderr.write('fatal: cannot start\n')
            sys.stderr.flush()
            return 2
        if self.options.noise:
            sys.stdout.write('Server starting... (not JSON)\n')
            sys.stdout.flush()
        for line in sys.stdin:
            line = line.strip()
            if line:
                self.handle(json.loads(line))
        while self.options.ignore_stdin_end:
            time.sleep(0.1)
        return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--version')
    parser.add_argument('--noise', action='store_true')
    parser.add_argument('--fail-init', action='store_true')
    parser.add_argument('--die-on-start', action='store_true')
    parser.add_argument('--no-extras', action='store_true')
    parser.add_argument('--many', type=int, default=0)
    parser.add_argument('--log')
    parser.add_argument('--delay', type=float, default=0.0)
    parser.add_argument('--ignore-stdin-end', action='store_true')
    parser.add_argument('--change-mixed-schema', action='store_true')
    return Server(parser.parse_args()).serve()


if __name__ == '__main__':
    sys.exit(main())
