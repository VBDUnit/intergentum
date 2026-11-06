# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os, sys, unittest
sys.path.insert(0, '/home/user/fmaos')
from tests.stand.smoke._support import SmokeStandCase
OUT = '/tmp/claude-0/-home-user-fmaos/964d6738-f773-5641-a696-25652d5ea859/scratchpad/smoke'

REVIEW_TOML = 'name = "review"\ntitle = "Concierge -> reviewer -> files-read"\ntimeout_sec = 120\n[expect]\nlast_answer_contains = "RESULT-REVIEW-OK"\n'
REVIEW_SCRIPT = '''def agent(request):
    if "You are the concierge" in request:
        if "RESULT-REVIEW-OK" in request:
            return "Reviewer says: RESULT-REVIEW-OK"
        if "SMOKE-REVIEW-3" in request:
            return "Waiting for the reviewer."
        return 'create_agent(role="reviewer", task="SMOKE-REVIEW-3. First load_skill(files-read). Read notes.txt and say what number it holds.")'
    if "You are a reviewer" in request:
        if "Skill files-read loaded" not in request:
            return 'load_skill(skill_name="files-read")'
        if 'read_file(path="notes.txt"' not in request:
            return 'read_file(path="notes.txt")'
        if 'write_file(path="forbidden.txt"' not in request:
            return 'write_file(path="forbidden.txt", text="must not be written")'
        return 'finish_task(answer="Status: done. notes.txt holds 1992. RESULT-REVIEW-OK")'
    return "UNKNOWN AGENT"

def human(conversation):
    if conversation == "":
        return "What number is in notes.txt?"
    if "RESULT-REVIEW-OK" in conversation:
        return "CLOSE"
    return "WAIT"
'''

GRAPH_TOML = 'name = "graph"\ntitle = "Concierge -> graph skill -> run_in_background + static_graph"\ntimeout_sec = 120\n[expect]\nlast_answer_contains = "RESULT-GRAPH-OK"\n'
GRAPH_SCRIPT = """CALL = '''tool: run_in_background
---
tool: static_graph
graph: |
  nodes:
    - name: echo
      node: script_node_python_simple
      script: |
        "GRAPH" + "-ANSWERED " + message
  links:
    - between: ["{{self}}", echo]
      direction: both
      description: the task and its answer
task: GRAPH-SMOKE-9'''

def agent(request):
    if "You are the concierge" in request:
        if "GRAPH-ANSWERED" in request:
            return "The graph answered: RESULT-GRAPH-OK"
        if "Skill how-to-make-static-graph loaded" not in request:
            return 'load_skill(skill_name="how-to-make-static-graph")'
        if "GRAPH-SMOKE-9" in request:
            return "The graph is running; I wait for its answer."
        return CALL
    return "UNKNOWN AGENT"

def human(conversation):
    if conversation == "":
        return "Run the echo graph"
    if "The graph answered" in conversation:
        return "CLOSE"
    return "WAIT"
"""

class More(SmokeStandCase):
    async def go(self, name, toml, script, files=None):
        answer = await self.run_scenario(self.scenario(name, toml, script, files))
        print('=====', name); print(answer)
        [folder] = self.run_folders(name)
        os.system(f'rm -rf {OUT}/run_{name}; cp -r {folder} {OUT}/run_{name}')

    async def test_review(self):
        await self.go('review', REVIEW_TOML, REVIEW_SCRIPT, {'workdir/notes.txt': '1992\n'})

    async def test_graph(self):
        await self.go('graph', GRAPH_TOML, GRAPH_SCRIPT)

if __name__ == '__main__':
    unittest.main()
