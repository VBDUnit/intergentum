# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A feed-only image handoff must survive delivery and appear in the final PowerPoint."""
import struct
import zipfile
from pathlib import Path

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase


class SpecialistTeamTest(SmokeStandCase):
    async def test_illustrated_slide(self):
        example = Path(ROOT, 'modules/diag_smoke/examples/specialist_team')
        answer = await self.run_scenario(str(example))
        folder, = map(Path, self.run_folders('specialist_team'))
        self.assertIn('**Outcome:** passed', answer, (folder / 'conversation.md').read_text()[-5000:])
        self.assertIn('TEAM DELIVERED with the revised title requested by the human.', answer)
        with zipfile.ZipFile(folder / 'workdir/guide.pptx') as slide:
            self.assertIsNone(slide.testzip())
            self.assertIn(b'Harbour at dusk', slide.read('ppt/slides/slide1.xml'))
            image, = (slide.read(name) for name in slide.namelist() if name.startswith('ppt/media/'))
            self.assertEqual(image[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(struct.unpack('>II', image[16:24]), (23, 11))
            recorded = (folder / 'workdir/recordings').glob('*/bodies/*.body')
            self.assertTrue(any(body.read_bytes() == image for body in recorded),
                            'the picture in the slide must be the image that actually travelled in the feeds')

    async def test_domain_modules_supply_their_own_specialists(self):
        cases = (
            ('graphics3d.artist', 'threed-modeling', 'scene_new', 'name: lighthouse\nunit: 0.01', '.m3d'),
            ('video_audio.editor', 'video-audio-synthesis', 'audio_generate',
             'wave: sine\nfrequency: 440\nseconds: 0.1\ndb: -6', '.wav'),
        )
        for role, skill, tool, arguments, extension in cases:
            with self.subTest(role=role):
                name = role.replace('.', '_')
                config = (f'name = "{name}"\ntimeout_sec = 60\n[root]\nkind = "agent"\nrole = "{role}"\n'
                          '[expect]\nlast_answer_contains = "DOMAIN DONE"')
                make = f'DOMAIN.CREATE\ntool: {tool}\n{arguments}'
                script = f'''def agent(request):
    if "DOMAIN.LOAD" not in request:
        return "DOMAIN.LOAD\\ntool: load_skill\\nskill_name: {skill}"
    if "DOMAIN.CREATE" not in request:
        return {make!r}
    for line in request.splitlines():
        if "attachment id=chunk_" in line and "{extension}" in line:
            return "DOMAIN DONE"
    return "Missing the expected work product."

def human(conversation):
    if not conversation:
        return "Create the requested sample."
    if "DOMAIN DONE" in conversation or "Missing the expected work product." in conversation:
        return "CLOSE"
    return "WAIT"
'''
                answer = await self.run_scenario(self.scenario(name, config, script))
                self.assertIn('**Outcome:** passed', answer, answer)
