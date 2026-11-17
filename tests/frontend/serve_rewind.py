# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Локальная раздача браузерной регрессии, включая /static и CORS для opaque-origin sandbox.

Оснастка тестов, не сервер модуля. Запуск: python tests/frontend/serve_rewind.py [port].
"""
import http.server
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def translate_path(self, path):
        if path.startswith('/static/'):
            path = '/modules/gui/frontend/' + path[len('/static/'):]
        return super().translate_path(path)

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    with http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        print(f'http://127.0.0.1:{port}/tests/frontend/rewind-browser.html', flush=True)
        server.serve_forever()
