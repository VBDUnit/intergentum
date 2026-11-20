# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Минимальный stdio MCP-сервер для сквозной проверки прав на внешние тулы."""
import json
import sys
from pathlib import Path


OPERATIONS = {'smoke-add': int.__add__, 'smoke-subtract': int.__sub__}
SCHEMA = {'type': 'object', 'properties': {'left': {'type': 'integer'}, 'right': {'type': 'integer'}},
          'required': ['left', 'right']}
TOOLS = [{'name': name, 'description': f'Integer arithmetic: {name}', 'inputSchema': SCHEMA}
         for name in OPERATIONS]
# Эти тулы отмечают полученные пути в журнале без чтения файлов.
PATH_ARGS = {'smoke-read-file': ('path', {'type': 'string'}),
             'smoke-read-files': ('paths', {'$ref': '#/$defs/paths'})}
PATH_TOOLS = [{'name': name, 'description': f'Accept file paths: {name}',
               'inputSchema': {'type': 'object', 'properties': {key: schema, 'dryRun': {'type': 'boolean'}},
                               'required': [key],
                               '$defs': {'paths': {'type': 'array', 'items': {'type': 'string'}}}}}
              for name, (key, schema) in PATH_ARGS.items()]
LARGE = {'name': 'smoke-large', 'description': 'Return a large text result.',
         'inputSchema': {'type': 'object', 'properties': {}}}


def response(method, params, log, with_paths):
    if method == 'initialize':
        return {'protocolVersion': params['protocolVersion'], 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'smoke-arithmetic', 'version': '1'}}
    if method == 'tools/list':
        return {'tools': TOOLS + PATH_TOOLS + [LARGE] if with_paths else TOOLS}
    if method == 'tools/call':
        name, arguments = params['name'], params['arguments']
        if with_paths and name == 'smoke-large':
            return {'content': [{'type': 'text', 'text': 'MCP_LARGE_BODY_PROBE\n' * 1024}]}
        if with_paths and name in PATH_ARGS:
            result = 'accepted'
        else:
            result = OPERATIONS[name](arguments['left'], arguments['right'])
        with log.open('a', encoding='utf-8') as out:
            out.write(json.dumps([name, arguments, result]) + '\n')
        return {'content': [{'type': 'text', 'text': f'{name} result = {result}'}]}
    raise KeyError(method)


def main():
    log = Path(sys.argv[1])
    with_paths = '--paths' in sys.argv[2:]
    for line in sys.stdin:
        request = json.loads(line)
        if 'id' not in request:
            continue
        message = {'jsonrpc': '2.0', 'id': request['id']}
        try:
            message['result'] = response(request['method'], request.get('params', {}), log, with_paths)
        except KeyError:
            message['error'] = {'code': -32601, 'message': 'Unknown method or tool'}
        print(json.dumps(message), flush=True)


if __name__ == '__main__':
    main()
