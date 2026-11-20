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


def response(method, params, log):
    if method == 'initialize':
        return {'protocolVersion': params['protocolVersion'], 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'smoke-arithmetic', 'version': '1'}}
    if method == 'tools/list':
        return {'tools': TOOLS}
    if method == 'tools/call':
        name, arguments = params['name'], params['arguments']
        result = OPERATIONS[name](arguments['left'], arguments['right'])
        with log.open('a', encoding='utf-8') as out:
            out.write(json.dumps([name, arguments, result]) + '\n')
        return {'content': [{'type': 'text', 'text': f'{name} result = {result}'}]}
    raise KeyError(method)


def main():
    log = Path(sys.argv[1])
    for line in sys.stdin:
        request = json.loads(line)
        if 'id' not in request:
            continue
        message = {'jsonrpc': '2.0', 'id': request['id']}
        try:
            message['result'] = response(request['method'], request.get('params', {}), log)
        except KeyError:
            message['error'] = {'code': -32601, 'message': 'Unknown method or tool'}
        print(json.dumps(message), flush=True)


if __name__ == '__main__':
    main()
