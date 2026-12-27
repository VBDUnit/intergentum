# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class FunctionSignatureSmokeTest(SmokeStandCase):
    async def test_report_and_file_repair(self):
        source = ('def draw(x, *points, width=2, color, **options):\n'
                  '    value = (x + sum(points)) * width + len(options)\n'
                  '    return f"{color}-{value}"\n'
                  'publish_result(draw(1,color="red"), draw(1,2,3,color="blue",width=4,edge=True))')
        bad = source.replace('1,color="red"', '1')
        path = 'signature_probe.py'
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: ' + path + '\ntext: |-\n  ' + bad.replace('\n', '\n  '),
            'tool: run_python_file\npath: ' + path,
            'tool: read_file_lines\npath: ' + path + '\nfrom_line: 4\nto_line: 4\nline_numbers: false',
            'tool: apply_diff\npath: ' + path + '\ndiff: |-\n  <<<<<<< SEARCH\n  ' + bad.splitlines()[-1]
            + '\n  =======\n  ' + source.splitlines()[-1] + '\n  >>>>>>> REPLACE',
            'tool: run_python_file\npath: ' + path,
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("SIGNATURE_STEP ")\n'
                  '    if step < len(calls): return "SIGNATURE_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("red-2 blue-25") >= 3 and "missing required keyword-only argument" in request: return "SIGNATURE PASS"\n'
                  '    return "SIGNATURE FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Run both drawing examples and repair the missing color in the saved script."\n'
                  '    if "SIGNATURE PASS" in conversation or "SIGNATURE FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'function_signature'
        folder = self.scenario(name, 'name = "function_signature"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "SIGNATURE PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('SIGNATURE PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())
