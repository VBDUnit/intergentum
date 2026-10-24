# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заглушка HTTP-поставщика для стенда инференса (ТЗ 2.2 §7.2: «либа — на локальном сокете-заглушке в тесте»):
настоящий сокет на 127.0.0.1, сценарий ответов по пути, запись принятых запросов. Ответ — статус, заголовки и тело
частями (`Transfer-Encoding: chunked`) с паузами между частями: так стенд видит поток SSE и его обрыв.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import http.server
import threading
import time


class Reply:
    """Ответ заглушки: `parts` — куски тела (байты или текст); `pause` — секунды перед каждым куском после первого;
    `cut` — оборвать соединение после кусков, не дописав конец потока."""

    def __init__(self, status=200, parts=(), *, content_type='text/event-stream', pause=0.0, cut=False, headers=()):
        self.status = status
        self.parts = [part.encode('utf-8') if isinstance(part, str) else part for part in parts]
        self.content_type = content_type
        self.pause = pause
        self.cut = cut
        self.headers = tuple(headers)


def sse_parts(text):
    """Поток SSE фикстуры — кусками по событию (пустая строка — граница события)."""
    events = text.replace('\r\n', '\n').split('\n\n')
    return [event + '\n\n' for event in events if event]


class HttpStub:
    """Сервер в своём потоке: `script[path]` — очередь ответов (последний повторяется), `requests` — что пришло."""

    def __init__(self):
        self.script = collections.defaultdict(list)
        self.requests = []
        self.connections = 0                            # принятых соединений: пул клиента их переиспользует
        self._lock = threading.Lock()
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def setup(self):
                with stub._lock:
                    stub.connections += 1
                super().setup()

            def log_message(self, *args):
                pass

            def do_GET(self):
                stub._serve(self, b'')

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                stub._serve(self, self.rfile.read(length))

            def do_CONNECT(self):
                with stub._lock:
                    stub.requests.append((self.command, self.path, dict(self.headers.items()), b''))
                self.send_response(403)                 # туннель заглушка не строит: виден сам запрос CONNECT
                self.send_header('Content-Length', '0')
                self.end_headers()

        self._server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, name='inference-http-stub', daemon=True)
        self._thread.start()

    @property
    def base_url(self):
        return f'http://127.0.0.1:{self._server.server_address[1]}/v1'

    def on(self, path, *replies):
        self.script[path].extend(replies)

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def _next(self, path):
        with self._lock:
            queue = self.script.get(path)
            if not queue:
                return Reply(404, ['no route'], content_type='text/plain')
            return queue.pop(0) if len(queue) > 1 else queue[0]

    def _serve(self, handler, body):
        with self._lock:
            self.requests.append((handler.command, handler.path, dict(handler.headers.items()), body))
        reply = self._next(handler.path)
        handler.send_response(reply.status)
        handler.send_header('Content-Type', reply.content_type)
        for name, value in reply.headers:
            handler.send_header(name, value)
        handler.send_header('Transfer-Encoding', 'chunked')
        handler.end_headers()
        try:
            for index, part in enumerate(reply.parts):
                if index and reply.pause:
                    time.sleep(reply.pause)
                handler.wfile.write(b'%x\r\n%s\r\n' % (len(part), part))
                handler.wfile.flush()
            if reply.cut:
                handler.close_connection = True
                return
            handler.wfile.write(b'0\r\n\r\n')
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            handler.close_connection = True            # клиент закрыл поток («достаточно») — штатно для заглушки
