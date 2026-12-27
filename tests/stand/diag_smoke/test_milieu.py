# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Execute the native model facade inside a stock copy of Intergentum."""
import json
from pathlib import Path

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase, trace_kit


HARNESS = """def agent(request):
    if "TRY MODEL" not in request:
        return "TRY MODEL\\ntool: run_python_file\\npath: temp/model.py\\npackages: FileProbe"
    if "nested publication" in request:
        return "MODEL PASS"
    return "MODEL FAILED"
def human(conversation):
    if conversation == "":
        return "Run the nested calculation."
    if "MODEL PASS" in conversation or "MODEL FAILED" in conversation:
        return "CLOSE"
    return "WAIT"
"""


class ModelSmoke(SmokeStandCase):
    async def test_nested_model(self):
        name = "milieu_model"
        facades = Path(__file__).resolve().parents[1] / "typhon_heavy" / "facades"
        settings = Path(self.user_dir) / "modules" / "typhon_heavy" / "settings.toml"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("[facades]\nextra_dirs = [" + json.dumps(str(facades)) + "]\n", encoding="utf-8")
        inner = ('print("nested preview")\npublish_result("nested publication")\n'
                 'with open("model.txt", "w") as f:\n    f.write(str(n*7))\nn*7')
        program = ('n = 9\nassert probe.calculate(%r) == 42\nassert n == 9\n'
                   'assert probe.generate("temporary = 5\\nout = temporary * 2") == 10\n'
                   '"MODEL PASS"' % inner)
        # Enable only this test package, in the temporary scenario role.
        role = (Path(ROOT) / 'modules/roles/.roles/worker.md').read_text(encoding='utf-8')
        role = role.replace('name: worker\n', 'name: model_tester\n', 1)
        policy = '      packages:\n        constraint: |\n          assert: const.false'
        self.assertEqual(role.count(policy), 2)
        role = role.replace(policy, policy.replace('const.false', 'str.value_in') +
                            '\n          values: ["FileProbe"]\n          case_sensitive: true')
        config = (f'name = "{name}"\ntimeout_sec = 120\n[root]\nkind = "agent"\nrole = "model_tester"\n'
                  '[expect]\nlast_answer_contains = "MODEL PASS"\n')
        folder = self.scenario(name, config, HARNESS,
                               {'roles/model_tester.md': role, 'workdir/temp/model.py': program})
        answer = await self.run_scenario(folder, 'user')
        run, = map(Path, self.run_folders(name))
        self.assertIn('**Outcome:** passed', answer, answer)
        self.assertEqual((run / 'workdir/model.txt').read_text(encoding='utf-8'), '42')
        recording, = (p for p in (run / 'workdir/recordings').iterdir() if p.is_dir())
        state = trace_kit().build(str(recording))
        acts = [*state.acts.values(), *state.dead.values()]
        agent, = [a for a in acts if a.kind == 'agent']
        runner, = [a for a in acts if a.tool == 'run_python']
        self.assertEqual(len([a for a in acts if a.tool == 'run_python_file']), 1)
        results = [m.text() for m in agent.feed if any(k[1] == 'answer' for k in m.meta)]
        self.assertIn("nested publication", "\n".join(results))
        self.assertTrue(any("nested preview" in m.text() for m in runner.feed))
