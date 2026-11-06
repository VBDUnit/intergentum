# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os, sys, unittest
sys.path.insert(0, '/home/user/fmaos')
from tests.stand.smoke._support import SmokeStandCase

TOML = 'name = "layout"\ntitle = "Concierge -> worker -> files"\ntimeout_sec = 200\n[expect]\nfiles = ["hello.txt"]\nlast_answer_contains = "RESULT-1992-OK"\n'
SCRIPT = '''def agent(request):
    if "You are the concierge" in request:
        if "RESULT-1992-OK" in request:
            return "Done: the worker wrote hello.txt. RESULT-1992-OK"
        if "SMOKE-TASK-7" in request:
            return "I handed the work to a worker and wait for its answer."
        return 'create_agent(role="worker", task="SMOKE-TASK-7. First load_skill(files). Then write 1992 into hello.txt and finish.")'
    if "You are a worker" in request:
        if "Skill files loaded" not in request:
            return 'load_skill(skill_name="files")'
        if 'write_file(path="hello.txt"' not in request:
            return 'write_file(path="hello.txt", text="1992")'
        if 'get_file_info(path="hello.txt"' not in request:
            return 'get_file_info(path="hello.txt")'
        return 'finish_task(answer="Status: done. hello.txt written. RESULT-1992-OK")'
    return "UNKNOWN AGENT"

def human(conversation):
    if conversation == "":
        return "Please write 1992 into hello.txt"
    if "RESULT-1992-OK" in conversation:
        return "CLOSE"
    return "WAIT"
'''

class Layout(SmokeStandCase):
    async def test_layout(self):
        answer = await self.run_scenario(self.scenario('layout', TOML, SCRIPT))
        print(answer)
        [folder] = self.run_folders('layout')
        print('FOLDER', folder)
        os.system(f'cp -r {folder} /tmp/claude-0/-home-user-fmaos/964d6738-f773-5641-a696-25652d5ea859/scratchpad/smoke/last_run')

if __name__ == '__main__':
    unittest.main()
