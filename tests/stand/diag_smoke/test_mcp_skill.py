# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатный run_smoke_scenario и права worker на тулы настоящего дочернего MCP-сервера."""
import json
import sys
from pathlib import Path

from tests.stand.diag_smoke._support import SmokeStandCase

SCENARIO = '''name = "mcp_arithmetic"
timeout_sec = 40
[root]
kind = "agent"
role = "worker"
[expect]
last_answer_contains = "MCP SMOKE PASSED"
'''

SCRIPT = r'''def quoted(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

def cwd_of(request):
    at = request.find("CWD<")
    if at < 0:
        return ""
    rest = request[at + 4:]
    return rest[:rest.find(">")]

def agent(request):
    step = request.count("MCPSTEP ")
    if step == 0:
        if 'When external MCP tools would help' not in request:
            return "MCP SMOKE FAILED: worker hint missing"
        return "MCPSTEP 0\ntool: load_skill\nskill_name: mcp"
    if "skill mcp loaded" not in request.lower():
        return "MCP SMOKE FAILED: skill missing"
    if step == 1:
        if "- `smoke_add`" not in request or "- `smoke_subtract`" not in request or "- `smoke_read_files`" not in request:
            return "MCP SMOKE FAILED: tool listing missing"
        return "MCPSTEP 1\ntool: smoke_add\nleft: 9\nright: 4"
    if step == 2:
        return "MCPSTEP 2\ntool: smoke_subtract\nleft: 9\nright: 4"
    if step == 3:
        return "MCPSTEP 3\ntool: smoke_subtract\nleft: 10\nright: 4"
    if step == 4:
        return "MCPSTEP 4\ntool: run_python\nscript: |\n  publish_result(\"C\" + \"WD<\" + os.getcwd() + \">\")\n"
    cwd = cwd_of(request)
    if not cwd:
        return "MCP SMOKE FAILED: working directory missing"
    if step == 5:
        return "MCPSTEP 5\ntool: smoke_read_file\npath: " + quoted(cwd + "/one.txt") + "\ndryrun: true"
    if step == 6:
        return ("MCPSTEP 6\ntool: smoke_read_files\npaths: [" + quoted(cwd + "/one.txt") + ", "
                + quoted(cwd + "/two.txt") + "]")
    if step == 7:
        return "MCPSTEP 7\ntool: smoke_read_file\npath: " + quoted(cwd + "/../outside.txt")
    if step == 8:
        return ("MCPSTEP 8\ntool: smoke_read_files\npaths: [" + quoted(cwd + "/one.txt") + ", "
                + quoted(cwd + "/../outside.txt") + "]")
    if step == 9:
        return "MCPSTEP 9\ntool: smoke_read_file\npath: one.txt"
    if step == 10:
        return "MCPSTEP 10\ntool: smoke_large"
    attachment_label = "is attached as "
    if step == 11:
        if attachment_label not in request or ".txt" not in request or "MCP_LARGE_BODY_PROBE" in request:
            return "MCP SMOKE FAILED: oversized output not stubbed"
        return "MCPSTEP 11\ntool: load_skill\nskill_name: files"
    if step == 12:
        identity_label = "You are agent "
        identity = request.find(identity_label)
        if identity < 0:
            return "MCP SMOKE FAILED: agent ID missing"
        identity_start = identity + len(identity_label)
        agent_id = request[identity_start:request.find(".", identity_start)]
        start = request.find(attachment_label) + len(attachment_label)
        end = request.find(".txt", start)
        path = "/mnt/attachments_in_feed_as_files/" + agent_id + "/" + request[start:end + 4]
        return "MCPSTEP 12\ntool: read_file\npath: " + quoted(path) + "\nmode: text\nmax_len: 64"
    if ("smoke-add result = 13" in request and "smoke-subtract result = 5" in request
            and "smoke-read-files result = accepted" in request and "MCP_LARGE_BODY_PROBE" in request):
        return "MCP SMOKE PASSED"
    return "MCP SMOKE FAILED: unexpected calls"

def human(conversation):
    if conversation == "":
        return "Use the MCP skill to check arithmetic and file argument permissions."
    if "MCP SMOKE " in conversation:
        return "CLOSE"
    return "WAIT"
'''


def preference_id(*parts):
    return '-'.join(part.encode('utf-8').hex() for part in parts)


class McpSkillSmokeTest(SmokeStandCase):
    async def test_concierge_mentions_mcp_when_module_is_loaded(self):
        scenario = SCENARIO.replace('mcp_arithmetic', 'mcp_concierge').replace('worker', 'concierge')
        script = '''def agent(request):
    if 'A worker can access additional MCP tools' in request:
        return 'MCP SMOKE PASSED'
    return 'MCP SMOKE FAILED: concierge hint missing'

def human(conversation):
    if conversation == '':
        return 'Acknowledge this task.'
    if 'MCP SMOKE ' in conversation:
        return 'CLOSE'
    return 'WAIT'
'''
        folder = self.scenario('mcp_concierge', scenario, script)
        answer = await self.run_scenario(folder)
        self.assertIn('**Outcome:** passed', answer)

    async def test_worker_uses_automatic_and_explicit_mcp_permissions(self):
        server = Path(__file__).parents[1] / 'mcp_tools' / 'fixtures' / 'arithmetic_server.py'
        config = Path(self.workdir, 'mcp.json')
        log = Path(self.workdir, 'arithmetic.jsonl')
        config.write_text(json.dumps({'mcpServers': {'arithmetic': {'command': sys.executable,
                               'args': [str(server), str(log), '--paths']}}}), encoding='utf-8')
        directory = Path(self.user_dir, 'modules', 'mcp_tools')
        directory.mkdir(parents=True)
        prefs = ['[configs]', f'files = [{json.dumps(str(config))}]', 'discover = false', 'watch = false']
        for arg, allowed in (('left', '9'), ('right', '4')):
            key = preference_id('arithmetic', 'smoke-subtract', arg)
            constraint = f'assert: str.value_in\nvalues: [{allowed!r}]'
            prefs += [f'[skill_arguments.{key}]', f'constraint = {json.dumps(constraint)}']
        (directory / 'settings.toml').write_text('\n'.join(prefs) + '\n', encoding='utf-8')

        folder = self.scenario('mcp_arithmetic', SCENARIO, SCRIPT,
                               files={'workdir/one.txt': 'one', 'workdir/two.txt': 'two'})
        answer = await self.run_scenario(folder, 'user')
        [run] = self.run_folders('mcp_arithmetic')
        conversation = Path(run, 'conversation.md').read_text(encoding='utf-8')
        self.assertIn('**Outcome:** passed', answer, conversation[-5000:])
        self.assertTrue(log.exists(), answer)
        work = Path(run, 'workdir')
        actual = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(actual[:2], [
            ['smoke-add', {'left': 9, 'right': 4}, 13],
            ['smoke-subtract', {'left': 9, 'right': 4}, 5],
        ])
        self.assertEqual(len(actual), 4, actual)
        single, batch = actual[2:]
        self.assertEqual((single[0], Path(single[1]['path']).resolve(), single[2]),
                         ('smoke-read-file', (work / 'one.txt').resolve(), 'accepted'))
        self.assertIs(single[1].get('dryRun'), True)
        self.assertEqual((batch[0], [Path(p).resolve() for p in batch[1]['paths']], batch[2]),
                         ('smoke-read-files', [(work / name).resolve() for name in ('one.txt', 'two.txt')], 'accepted'))
