# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class DictionaryUnionSmokeTest(SmokeStandCase):
    async def test_merge_and_repair_saved_source(self):
        source = ("defaults = {'width': 2, 'color': 'red'}\n"
                  "settings = defaults | {'width': 4}\n"
                  "alias = settings\n"
                  "alias |= [('width', 8), ('edge', 1)]\n"
                  "publish_result(','.join(settings), settings['width'], alias['edge'], defaults['width'])")
        bad = source.replace("defaults | {'width': 4}", "defaults | [('width', 4)]")
        path = 'merge_settings.py'
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: ' + path + '\ntext: |-\n  ' + bad.replace('\n', '\n  '),
            'tool: run_python_file\npath: ' + path,
            'tool: read_file_lines\npath: ' + path + '\nfrom_line: 2\nto_line: 2\nline_numbers: false',
            'tool: apply_diff\npath: ' + path + '\ndiff: |-\n  <<<<<<< SEARCH\n  ' + bad.splitlines()[1]
            + '\n  =======\n  ' + source.splitlines()[1] + '\n  >>>>>>> REPLACE',
            'tool: run_python_file\npath: ' + path,
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("MERGE_STEP ")\n'
                  '    if step < len(calls): return "MERGE_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("width,color,edge 8 1 2") >= 3 and "unsupported operand type(s) for |" in request: return "MERGE PASS"\n'
                  '    return "MERGE FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Merge the settings and repair the saved script."\n'
                  '    if "MERGE PASS" in conversation or "MERGE FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'dictionary_union'
        folder = self.scenario(name, 'name = "dictionary_union"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "MERGE PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('MERGE PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())
