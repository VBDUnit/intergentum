# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Loopback LM Studio test server for catalogue discovery and chat. Run with python -m tests.stand.inference.lmstudio_server."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import random
import threading

INSTALLED = 'qwen3-4b-instruct'
LOADED = 'cdiamond/qwen3.8-27b-imatrix-nvfp4-mtp-reasoning'
CATALOG = (INSTALLED, *(f'test-model-{i}' for i in range(54)), LOADED)


class LMStudioServer(ThreadingHTTPServer):
    def __init__(self, port=0):
        super().__init__(('127.0.0.1', port), Handler)
        self.calls = []
        self.answer = ' '.join(random.choices(('apricot', 'comet', 'waffle', 'volcano', 'tuba'), k=5))

    @property
    def base_url(self):
        return f'http://127.0.0.1:{self.server_port}/v1'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def reply(self, body, status=200, content_type='application/json'):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append(('GET', self.path, None))
        if self.path == '/api/v1/models':
            rows = [{'key': name, 'type': 'llm', 'capabilities': {'vision': name == LOADED},
                     'loaded_instances': [{'id': name, 'config': {'context_length': 128000}}]
                     if name == LOADED else []} for name in CATALOG]
            self.reply({'models': rows})
        elif self.path == '/api/v0/models':
            self.reply({'data': [{'id': name, 'type': 'llm', 'state': 'not-loaded'} for name in CATALOG[:-1]] + [
                                 {'id': LOADED, 'type': 'vlm', 'state': 'loaded', 'loaded_context_length': 128000}]})
        elif self.path == '/v1/models':
            self.reply({'object': 'list', 'data': [{'id': name, 'object': 'model'} for name in CATALOG]})
        else:
            self.reply({'error': 'Unknown endpoint'}, 404)

    def do_POST(self):
        if self.path != '/v1/chat/completions':
            return self.reply({'error': 'Unknown endpoint'}, 404)
        try:
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            model = body['model']
        except (ValueError, KeyError, TypeError):
            return self.reply({'error': 'Invalid chat request'}, 400)
        self.server.calls.append(('POST', self.path, model))
        if model != LOADED:
            return self.reply({'error': 'Model is not loaded'}, 400)
        base = {'id': 'chatcmpl-test', 'model': model, 'created': 1}
        if not body.get('stream'):
            message = {'role': 'assistant', 'content': self.server.answer}
            return self.reply({**base, 'object': 'chat.completion',
                               'choices': [{'index': 0, 'message': message, 'finish_reason': 'stop'}]})
        frames = []
        for word in self.server.answer.split():
            frames.append({'index': 0, 'delta': {'content': word + ' '}, 'finish_reason': None})
        frames.append({'index': 0, 'delta': {}, 'finish_reason': 'stop'})
        events = ['data: ' + json.dumps({**base, 'object': 'chat.completion.chunk', 'choices': [frame]})
                  for frame in frames]
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()
        for event in [*events, 'data: [DONE]']:
            data = (event + '\n\n').encode()
            self.wfile.write(f'{len(data):x}\r\n'.encode() + data + b'\r\n')
            self.wfile.flush()
        self.wfile.write(b'0\r\n\r\n')


@contextmanager
def running():
    with LMStudioServer() as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=1234)
    with LMStudioServer(parser.parse_args().port) as server:
        print(server.base_url, flush=True)
        server.serve_forever()
