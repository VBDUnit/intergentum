# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os
from pathlib import Path
import shutil

from tests.stand.diag_smoke._support import SmokeStandCase


class KeywordBuiltinsSmokeTest(SmokeStandCase):
    async def test_report_and_file_repair(self):
        source = (r'words = b"b,a,\xff".decode(errors="replace").split(",")' + "\n"
                  "words.sort(reverse=True)\n"
                  "pairs = list(enumerate(iterable=words, start=7))\n"
                  "publish_result(pairs[1][0], pairs[1][1], min([], default=42), pairs[0][1])")
        bad = source.replace('decode(errors=', 'decode("ascii", encoding="utf-8", errors=')
        path = 'keyword_probe.py'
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
                  '    step = request.count("KEYWORD_STEP ")\n'
                  '    if step < len(calls): return "KEYWORD_STEP " + str(step) + "\\n" + calls[step]\n'
                  '    if request.count("8 b 42 �") >= 3 and "multiple values" in request: return "KEYWORD PASS"\n'
                  '    return "KEYWORD FAIL"\n'
                  'def human(conversation):\n'
                  '    if conversation == "": return "Decode, sort and enumerate the records and repair the source file."\n'
                  '    if "KEYWORD PASS" in conversation or "KEYWORD FAIL" in conversation: return "CLOSE"\n'
                  '    return "WAIT"\n')
        name = 'keyword_builtins'
        folder = self.scenario(name, 'name = "keyword_builtins"\ntimeout_sec = 120\n[root]\nkind = "agent"\n'
                               'role = "worker"\n[expect]\nlast_answer_contains = "KEYWORD PASS"\n', script)
        answer = await self.run_scenario(folder)
        run, = map(Path, self.run_folders(name))
        keep = os.environ.get('FMAOS_SMOKE_KEEP')
        if keep:
            shutil.copytree(run, Path(keep) / run.name)
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertIn('KEYWORD PASS', answer)
        self.assertEqual((run / 'workdir' / path).read_text().splitlines(), source.splitlines())
