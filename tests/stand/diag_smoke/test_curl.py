# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A recognized SafeShell invocation against a real HTTP peer and the real file acts."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import threading

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase


class Peer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.command, self.path, self.headers.get('User-Agent')))
        if self.path == '/slow':
            self.server.wait_slow.wait(2)
            return
        if self.path == '/drip':
            # Data arrives within the socket idle timeout, but beyond the total transfer deadline.
            self.send_response(200)
            self.send_header('Content-Length', '24')
            self.end_headers()
            for _ in range(24):
                try:
                    self.wfile.write(b'.')
                except OSError:
                    self.server.drip_closed.set()
                    break
                self.server.wait_slow.wait(0.06)
            return
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/data')
        elif self.path == '/missing':
            self.send_response(404)
        else:
            self.send_response_only(103)
            self.send_header('Link', '</image>')
            self.end_headers()
            self.send_response(200)
        self.send_header('X-Repeat', 'one')
        self.send_header('X-Repeat', 'two')
        self.end_headers()
        self.wfile.write(b'x\0y')

    def do_HEAD(self):
        self.server.requests.append((self.command, self.path, None))
        self.send_response(200)
        self.send_header('X-Checked', 'yes')
        self.end_headers()

    def do_POST(self):
        self.server.requests.append((self.command, self.path, None))
        self.server.uploads.append(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'accepted')

    def log_message(self, *args):
        pass


class CurlSmokeTest(SmokeStandCase):
    async def test_real_transfer(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Peer)
        server.requests = []
        server.uploads = []
        server.wait_slow = threading.Event()
        server.drip_closed = threading.Event()
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.wait_slow.set)
        url = f'http://127.0.0.1:{server.server_port}'
        commands = [
            f'curl -fsSL -m 15 -D headers -o payload -w "HTTP-%{{http_code}}" {url}/redirect',
            f'curl -sS --data-binary @payload -o posted {url}/submit',
            f'curl -fsS -o payload {url}/missing',
            f'curl -sSG -A test-agent -o /dev/null --data-urlencode "q=hello world" {url}/query?first=1',
            f'curl -sS -m 0.2 -o payload {url}/slow',
            f'curl -sS -m 0.3 -w "DRIP-%{{http_code}}" -o payload {url}/drip',
            f'curl -o collision -D ./collision {url}/unrequested',
            f'curl -o collision {url}/unrequested {url}/second',
            f'curl -sS --json @- -o empty {url}/stdin',
            f'mkdir -p out && cd out && curl -fsSI -o head {url}/meta',
            f'cd out && curl -fsSi -o included {url}/data',
            f'cd out && curl -sS --data-binary @head -o posted {url}/nested',
            f'curl -sS -X HEAD -o custom {url}/meta-custom',
            f'curl -sS -o payload {url}/blocked-before-network',
        ]
        script = ('LINES = ' + repr(commands) + '\n' +
                  'def agent(request):\n'
                  '    step = request.count("CURLSTEP ")\n'
                  '    if step < len(LINES):\n'
                  '        mode = ". r" if "/blocked-before-network" in LINES[step] else ". rw"\n'
                  '        return "CURLSTEP " + str(step) + "\\ntool: run_shell_command\\ncommands: curl\\n'
                  'paths: " + mode + "\\nline: " + LINES[step]\n'
                  '    return "CURL DONE status=" + str("HTTP-200" in request) + '
                  '" failure=" + str("404" in request) + '
                  '" timeout=" + str("Operation timed out" in request) + '
                  '" collision=" + str("Use distinct files" in request) + '
                  '" multi=" + str("executes one transfer" in request)\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Run the local HTTP checks."\n'
                  '    if "CURL DONE" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        # A curl grant for this smoke role only. Production role policies are independent.
        role = (Path(ROOT) / 'modules/roles/.roles/worker.md').read_text(encoding='utf-8')
        role = role.replace('name: worker\n', 'name: curl_tester\n', 1)
        shell_commands = 'values: ["patch", "publish_result"]'
        self.assertEqual(role.count(shell_commands), 1)
        role = role.replace(shell_commands, 'values: ["curl"]')
        scenario = self.scenario('shell_curl', 'name = "shell_curl"\ntimeout_sec = 120\n'
                                 '[root]\nkind = "agent"\nrole = "curl_tester"\n'
                                 '[expect]\nlast_answer_contains = "CURL DONE"\n',
                                 script, {'roles/curl_tester.md': role})
        answer = await self.run_scenario(scenario)
        [folder] = self.run_folders('shell_curl')
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(folder, Path(keep) / Path(folder).name)
        self.assertIn('CURL DONE status=True failure=True timeout=True collision=True multi=True', answer)
        work = Path(folder) / 'workdir'
        self.assertEqual((work / 'payload').read_bytes(), b'x\0y')
        self.assertEqual((work / 'posted').read_bytes(), b'accepted')
        head = (work / 'out' / 'head').read_bytes()
        self.assertIn(b'X-Checked: yes\r\n', head)
        self.assertEqual((work / 'out' / 'posted').read_bytes(), b'accepted')
        self.assertEqual((work / 'custom').read_bytes(), b'')
        self.assertTrue((work / 'out' / 'included').read_bytes().endswith(b'\r\n\r\nx\0y'))
        self.assertEqual(server.uploads, [b'x\0y', b'', head])
        self.assertIn(('GET', '/query?first=1&q=hello%20world', 'test-agent'), server.requests)
        self.assertTrue(server.drip_closed.is_set(), 'The peer should observe cancellation during the response.')
        self.assertIn(('GET', '/slow', 'curl/SafeShell'), server.requests)
        seen = [path for _, path, _ in server.requests]
        self.assertNotIn('/unrequested', seen)
        self.assertNotIn('/blocked-before-network', seen)
        self.assertFalse((work / 'collision').exists())
        heads = (work / 'headers').read_bytes()
        self.assertIn(b'103 Early Hints', heads)
        self.assertIn(b'302 Found', heads)
        self.assertIn(b'X-Repeat: one\r\nX-Repeat: two\r\n', heads)
