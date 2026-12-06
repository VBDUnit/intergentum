# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Exercise the published research roles with a recognized shell call and a local HTTP peer."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import threading
from unittest.mock import patch

from tests.stand.diag_smoke._support import SmokeStandCase


class Peer(BaseHTTPRequestHandler):
    def respond(self):
        self.server.requests.append((self.command, self.path))
        self.send_response(200)
        self.send_header('X-Research', 'headers-ok')
        self.end_headers()
        if self.command == 'GET':
            self.wfile.write(b'\xffsource-bytes' if self.path in ('/binary', '/output') else b'source-data')

    do_GET = do_HEAD = do_POST = respond

    def log_message(self, *args):
        pass


class ResearchCurlSmokeTest(SmokeStandCase):
    async def exercise(self, role, save):
        peer = ThreadingHTTPServer(('127.0.0.1', 0), Peer)
        peer.requests = []
        self.addCleanup(peer.server_close)
        thread = threading.Thread(target=peer.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(peer.shutdown)
        url = f'http://127.0.0.1:{peer.server_port}'
        name = 'research_curl_' + role.split('.')[-1]
        work = Path(self.workdir) / 'smoke_runs' / (name + '_fixture') / 'workdir'
        destination = work / 'research' / 'source data.txt'
        lines = [
            (f'curl -fsSL "{url}/data?a=1&b=2"', ''),
            (f'curl -I {url}/headers', ''),
            (f'curl {url}/binary', ''),
            (f'curl -G --data-urlencode x=y {url}/blocked', ''),
            (f'curl --json @- {url}/blocked', ''),
            (f'curl -sSLooutside {url}/blocked', ''),
            (f'curl --data-binary @private.txt {url}/blocked', ''),
            (f'curl -X POST {url}/blocked', ''),
            (f'curl {url}/blocked > private.txt', ''),
            (f'echo hi && curl {url}/blocked', ''),
            (f'curl {url}/blocked', '. rw'),
            (f'curl -o "{work.as_posix()}/private.txt" {url}/blocked', 'research w' if save else ''),
            (f'curl -o "{destination.as_posix()}" {url}/output', 'research w' if save else ''),
        ]
        calls = ['tool: run_shell_command\ncommands: curl\nline: ' + line + ('\npaths: ' + paths if paths else '')
                 for line, paths in lines]
        script = ('CALLS = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    n = request.count("RESEARCH_STEP ")\n'
                  '    if n < len(CALLS): return "RESEARCH_STEP " + str(n) + "\\n" + CALLS[n]\n'
                  '    return "RESEARCH_DONE " + str("headers-ok" in request and "source-data" in request)\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Run the checks."\n'
                  '    if "RESEARCH_DONE" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        scenario = self.scenario(name, f'name = "{name}"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                                 f'role = "{role}"\n[expect]\nlast_answer_contains = "RESEARCH_DONE"\n',
                                 script, {'workdir/research/seed': 'seed', 'workdir/private.txt': 'original'})
        with patch('modules.diag_smoke.tools.run._stamp', return_value='fixture'):
            answer = await self.run_scenario(scenario)
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(work.parent, Path(keep) / work.parent.name)
        self.assertIn('RESEARCH_DONE True', answer)
        expected = [('GET', '/data?a=1&b=2'), ('HEAD', '/headers'), ('GET', '/binary')]
        if save:
            expected.append(('GET', '/output'))
        self.assertEqual(peer.requests, expected)
        self.assertEqual((work / 'private.txt').read_text(), 'original')
        self.assertEqual(destination.exists(), save)
        if save:
            self.assertEqual(destination.read_bytes(), b'\xffsource-bytes')

    async def test_tiny(self):
        await self.exercise('universal_access.research.tiny', False)

    async def test_large_searcher(self):
        await self.exercise('universal_access.research.large.searcher', True)
