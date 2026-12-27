# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарная модель редактирует один скрипт. Содержимое вложений проверяет стенд."""
import importlib
from pathlib import Path
import textwrap

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase


SCENARIO = '''name = "pillow_animation"
timeout_sec = 120
[root]
kind = "agent"
role = "images.artist"
[expect]
files = ["temp/animation.py"]
last_answer_contains = "ANIMATION DONE"
'''

EXAMPLE = Path(ROOT, 'modules/images/.skills/images-animation/references/motion.md')
PROGRAM = EXAMPLE.read_text(encoding='utf-8').split('~~~python\n', 1)[1].split('~~~', 1)[0]

RUN = 'tool: run_python_file\npath: temp/animation.py\npackages: Pillow'
STEPS = [
    'tool: load_skill\nskill_name: files',
    'tool: load_skill\nskill_name: images-animation',
    'tool: write_file\npath: temp/animation.py\ntext: |\n' + textwrap.indent(PROGRAM, '  '),
    RUN,
    'tool: read_file_lines\npath: temp/animation.py\nfrom_line: 2\nto_line: 2\nline_numbers: false',
    '''tool: apply_diff
path: temp/animation.py
diff: |
  <<<<<<< SEARCH
  ink = "green"
  =======
  ink = "white"
  >>>>>>> REPLACE''',
    RUN,
]

MODEL = f'''def agent(request):
    steps = {STEPS!r}
    step = request.count("ANIMATION-STEP ")
    if step < len(steps):
        return "ANIMATION-STEP " + str(step) + "\\n" + steps[step]
    refs = []
    for line in request.splitlines():
        if "attach_" in line and ".png" in line:
            ref = line.split("attach_")[-1].split(".png")[0]
            if ref not in refs:
                refs.append(ref)
    if len(refs) == 2:
        return "ANIMATION DONE"
    return "ANIMATION FAILED " + str(refs)

def human(conversation):
    if conversation == "":
        return "Make a two-frame animation, revise the second frame and send both versions."
    if "ANIMATION DONE" in conversation or "ANIMATION FAILED" in conversation:
        return "CLOSE"
    return "WAIT"
'''


class PillowSmokeTest(SmokeStandCase):
    async def test_artist_edits_and_republishes_saved_script(self):
        name = 'pillow_animation'
        answer = await self.run_scenario(self.scenario(name, SCENARIO, MODEL))
        folder, = map(Path, self.run_folders(name))
        self.assertIn('**Outcome:** passed', answer, (folder / 'conversation.md').read_text()[-3000:])
        work = folder / 'workdir'
        self.assertIn('ink = "white"', (work / 'temp/animation.py').read_text())
        self.assertFalse(list((work / 'temp').glob('*.png')))
        mi = importlib.import_module('modules.images.lib.microimg')
        seconds = set()
        for body in (work / 'recordings').glob('*/bodies/*.body'):
            data = body.read_bytes()
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):
                continue
            animation = mi.decode(data, want_format='bgr8')
            if len(animation.frames) != 2:
                continue
            first, second = animation.frames
            self.assertEqual(animation.meta.loop_count, 3)
            self.assertEqual((first.width, first.height), (48, 32))
            self.assertEqual((first.duration_ms, second.duration_ms), (400, 400))
            self.assertEqual(first.data, b'\x00\x00\xff' * (48 * 32))
            seconds.add(second.data)
        self.assertEqual(seconds, {bgr * (48 * 32) for bgr in (b'\xff\0\0', b'\0\x80\0', b'\xff\xff\xff')})
