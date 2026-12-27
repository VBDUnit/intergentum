# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class LoopElseSmokeTest(SmokeStandCase):
    async def test_lookup_and_file_repair(self):
        source = ("def lookup(key):\n"
                  "    for value in [2, 4]:\n"
                  "        if value == key: break\n"
                  "    else:\n"
                  "        return 0\n"
                  "    return value * 10\n"
                  "while False: pass\n"
                  "else: publish_result(lookup(4), lookup(5))")
        bad = source.replace("        return 0", "        continue")
        path = 'loop_probe.py'
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: ' + path + '\ntext: |-\n  ' + bad.replace('\n', '\n  '),
            'tool: run_python_file\npath: ' + path,
            'tool: read_file_lines\npath: ' + path + '\nfrom_line: 5\nto_line: 5\nline_numbers: false',
            'tool: apply_diff\npath: ' + path + '\ndiff: |-\n  <<<<<<< SEARCH\n  ' + bad.splitlines()[4]
            + '\n  =======\n  ' + source.splitlines()[4] + '\n  >>>>>>> REPLACE',
            'tool: run_python_file\npath: ' + path,
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("LOOP_STEP ")\n'
                  '    if step < len(calls): return "LOOP_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("40 0") >= 3 and "outside loop" in request: return "LOOP PASS"\n'
                  '    return "LOOP FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Look up a present and a missing record and repair the source file."\n'
                  '    if "LOOP PASS" in conversation or "LOOP FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'loop_else'
        folder = self.scenario(name, 'name = "loop_else"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "LOOP PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('LOOP PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())
