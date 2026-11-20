# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатный run_smoke_scenario, роль worker и два тула настоящего дочернего MCP-сервера."""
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

SCRIPT = r'''def agent(request):
    step = request.count("MCPSTEP ")
    if step == 0:
        return "MCPSTEP 0\ntool: load_skill\nskill_name: mcp"
    if "skill mcp loaded" not in request.lower():
        return "MCP SMOKE FAILED: skill missing"
    if step == 1:
        if "- `smoke_add`" not in request or "- `smoke_subtract`" not in request:
            return "MCP SMOKE FAILED: tool listing missing"
        return "MCPSTEP 1\ntool: smoke_add\nleft: 9\nright: 4"
    if step == 2:
        return "MCPSTEP 2\ntool: smoke_subtract\nleft: 9\nright: 4"
    if step == 3:
        return "MCPSTEP 3\ntool: smoke_add\nleft: 10\nright: 4"
    if "smoke-add result = 13" in request and "smoke-subtract result = 5" in request and "smoke-add result = 14" not in request:
        return "MCP SMOKE PASSED"
    return "MCP SMOKE FAILED: unexpected calls"

def human(conversation):
    if conversation == "":
        return "Use the MCP skill to check addition and subtraction."
    if "MCP SMOKE " in conversation:
        return "CLOSE"
    return "WAIT"
'''


def preference_id(*parts):
    return '-'.join(part.encode('utf-8').hex() for part in parts)


class McpSkillSmokeTest(SmokeStandCase):
    async def test_worker_loads_mcp_permissions_and_calls_both_stdio_tools(self):
        server = Path(__file__).parents[1] / 'mcp_tools' / 'fixtures' / 'arithmetic_server.py'
        config = Path(self.workdir, 'mcp.json')
        log = Path(self.workdir, 'arithmetic.jsonl')
        config.write_text(json.dumps({'mcpServers': {'arithmetic': {'command': sys.executable,
                               'args': [str(server), str(log)]}}}), encoding='utf-8')
        directory = Path(self.user_dir, 'modules', 'mcp_tools')
        directory.mkdir(parents=True)
        prefs = ['[configs]', f'files = [{json.dumps(str(config))}]', 'discover = false', 'watch = false']
        for tool in ('smoke-add', 'smoke-subtract'):
            for arg, allowed in (('left', '9'), ('right', '4')):
                key = preference_id('arithmetic', tool, arg)
                constraint = f'assert: str.value_in\nvalues: [{allowed!r}]'
                prefs += [f'[skill_arguments.{key}]', f'constraint = {json.dumps(constraint)}']
        (directory / 'settings.toml').write_text('\n'.join(prefs) + '\n', encoding='utf-8')

        folder = self.scenario('mcp_arithmetic', SCENARIO, SCRIPT)
        answer = await self.run_scenario(folder, 'user')
        [run] = self.run_folders('mcp_arithmetic')
        conversation = Path(run, 'conversation.md').read_text(encoding='utf-8')
        self.assertIn('**Outcome:** passed', answer, conversation[-5000:])
        self.assertTrue(log.exists(), answer)
        self.assertEqual([json.loads(line) for line in log.read_text().splitlines()], [
            ['smoke-add', {'left': 9, 'right': 4}, 13],
            ['smoke-subtract', {'left': 9, 'right': 4}, 5],
        ])
