# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class SliceAssignmentSmokeTest(SmokeStandCase):
    async def test_slice_repair(self):
        source = ("a = [0,1,2,3]\n"
                  "a[1:3] = range(4,7)\n"
                  "a[::2] = [8,9,10]\n"
                  "publish_result(a)")
        bad = source.replace("[8,9,10]", "[8,9]")
        path = 'slice_report.py'
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: ' + path + '\ntext: |-\n  ' + bad.replace('\n', '\n  '),
            'tool: run_python_file\npath: ' + path,
            'tool: read_file_lines\npath: ' + path + '\nfrom_line: 3\nto_line: 3\nline_numbers: false',
            'tool: apply_diff\npath: ' + path + '\ndiff: |-\n  <<<<<<< SEARCH\n  ' + bad.splitlines()[2]
            + '\n  =======\n  ' + source.splitlines()[2] + '\n  >>>>>>> REPLACE',
            'tool: run_python_file\npath: ' + path,
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("SLICE_STEP ")\n'
                  '    if step < len(calls): return "SLICE_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("[8, 4, 9, 6, 10]") >= 3 and "attempt to assign sequence of size 2 to extended slice of size 3" in request: return "SLICE PASS"\n'
                  '    return "SLICE FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Replace the list slices and repair the saved script."\n'
                  '    if "SLICE PASS" in conversation or "SLICE FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'slice_assignment'
        folder = self.scenario(name, 'name = "slice_assignment"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "SLICE PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('SLICE PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())

    async def test_report_using_all_six_language_features(self):
        source = """def report(rows, *, prefix, **options):
    config = {'width': 2} | options
    out = list(rows)
    out[1:3] = range(config['width'])
    for number in out:
        if number < 0: break
    else:
        return ("ready " f"{prefix}:{max(out, default=0)}")
    return "invalid"
publish_result(report([3,5,7,9], prefix='slice', width=4))"""
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: combined.py\ntext: |-\n  ' + source.replace('\n', '\n  '),
            'tool: run_python_file\npath: combined.py',
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("REPORT_STEP ")\n'
                  '    if step < len(calls): return "REPORT_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("ready slice:9") >= 3: return "REPORT PASS"\n'
                  '    return "REPORT FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Run the combined report."\n'
                  '    if "REPORT PASS" in conversation or "REPORT FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'six_features'
        folder = self.scenario(name, 'name = "six_features"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "REPORT PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('REPORT PASS', answer)
        self.assertEqual((run / 'workdir' / 'combined.py').read_text().splitlines(), source.splitlines())
