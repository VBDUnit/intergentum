# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class AdjacentLiteralsSmokeTest(SmokeStandCase):
    async def test_report_and_file_repair(self):
        source = 'value = ("Отчёт "  # заголовок\n         f"{6 * 7:0{3}d}: " "готов")\npublish_result(value)'
        bad = source.replace('"Отчёт "', 'b"report "')
        path = 'concat_probe.py'
        calls = [
            'tool: load_skill\nskill_name: files',
            'tool: calculate\nexpression: |-\n  ' + source.replace('publish_result(', 'print(').replace('\n', '\n  '),
            'tool: run_python\nscript: |-\n  ' + source.replace('\n', '\n  '),
            'tool: write_file\npath: ' + path + '\ntext: |-\n  ' + bad.replace('\n', '\n  '),
            'tool: run_python_file\npath: ' + path,
            'tool: read_file_lines\npath: ' + path + '\nfrom_line: 1\nto_line: 1\nline_numbers: false',
            'tool: apply_diff\npath: ' + path + '\ndiff: |-\n  <<<<<<< SEARCH\n  ' + bad.splitlines()[0]
            + '\n  =======\n  ' + source.splitlines()[0] + '\n  >>>>>>> REPLACE',
            'tool: run_python_file\npath: ' + path,
        ]
        script = ('calls = ' + repr(calls) + '\n'
                  'def agent(request):\n'
                  '    step = request.count("CONCAT_STEP ")\n'
                  '    if step < len(calls): return "CONCAT_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("Отчёт 042: готов") >= 3 and "cannot mix bytes" in request: return "CONCAT PASS"\n'
                  '    return "CONCAT FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Run the report examples and repair the source file."\n'
                  '    if "CONCAT PASS" in conversation or "CONCAT FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'adjacent_literals'
        folder = self.scenario(name, 'name = "adjacent_literals"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "CONCAT PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('CONCAT PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())
