# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A feed-only image handoff must survive delivery and appear in the final PowerPoint."""
import io
import struct
import zipfile
from pathlib import Path

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase, body_tokens, trace_kit


class SpecialistTeamTest(SmokeStandCase):
    async def test_mixed_attachment_lists_under_stock_role_rights(self):
        config = '''name = "mixed_attachments"
timeout_sec = 90
[root]
kind = "agent"
role = "worker"
[expect]
last_answer_contains = "HANDOFF COMPLETE"
'''
        script = r'''def reference(request, filename):
    for part in request.split("attach_")[1:]:
        if filename in part:
            return "attach_" + part.split(filename)[0] + filename
    return ""

def agent(request):
    a = reference(request, "__first.txt")
    b = reference(request, "__second.txt")
    if "You are a reviewer:" in request:
        if "REVIEW.PARENT" not in request:
            return "REVIEW.PARENT\ntool: get_alive_parent_id\nagents: true"
        if "REVIEW.PREVIEW" not in request:
            parent = request.split("nearest live ancestor: ")[-1].split()[0]
            return "REVIEW.PREVIEW\ntool: send_message\ntarget_activity_id: " + parent + \
                   "\ntext: Preview ready\nchunks: [" + b + "; " + a + ", " + b + "]"
        return "REVIEW.DONE\ntool: finish_task\nanswer: Review completed\nattachments: " + a + ";" + b + "," + a
    for stem in ["first", "second"]:
        if "READ." + stem not in request:
            return "READ." + stem + "\ntool: read_binary_file\npath: " + stem + ".txt"
    materials = "\ntask: Check the files and return them.\nattachments: " + a + ", " + b + "; " + a
    if "DENIED.REQUEST" not in request:
        return "DENIED.REQUEST\ntool: create_agent\nrole: universal_access.research.tiny" + materials
    if "CHECK.REQUEST" not in request:
        return "CHECK.REQUEST\ntool: create_agent\nrole: reviewer" + materials
    if "Review completed" in request:
        return "HANDOFF COMPLETE"
    return "Waiting for the review."

def human(conversation):
    if not conversation:
        return "Have the reviewer check first.txt and second.txt."
    if "HANDOFF COMPLETE" in conversation:
        return "CLOSE"
    return "WAIT"
'''
        scenario = self.scenario('mixed_attachments', config, script, {
            'workdir/first.txt': 'first', 'workdir/second.txt': 'second'})
        answer = await self.run_scenario(scenario)
        folder, = map(Path, self.run_folders('mixed_attachments'))
        self.assertIn('**Outcome:** passed', answer, (folder / 'conversation.md').read_text()[-2500:])
        recording, = (p for p in (folder / 'workdir/recordings').iterdir() if p.is_dir())
        state = trace_kit().build(str(recording))
        activities = [*state.acts.values(), *state.dead.values()]
        worker, reviewer = sorted((a for a in activities if a.kind == 'agent'), key=lambda a: a.created)
        self.assertEqual(sum(a.tool == 'read_binary_file' for a in activities), 2)
        self.assertTrue(any('argument «attachments» failed' in m.text() for m in worker.feed))

        def ids(message):
            return [chunk.id for chunk in message.chunks if chunk.text is None]

        first, second = [ids(m)[0] for m in worker.feed if len(ids(m)) == 1]
        self.assertNotEqual(first, second)
        self.assertIn([first, second, first], [ids(m) for m in reviewer.feed])
        self.assertEqual([ids(m) for m in worker.feed if 'Preview ready' in m.text()], [[second, first, second]])
        self.assertEqual([ids(m) for m in worker.feed if 'Review completed' in m.text()], [[first, second, first]])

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

    async def test_concierge_delivers_selected_versions(self):
        example = Path(ROOT, 'modules/diag_smoke/examples/specialist_team')
        # diag_smoke turns GUI off. In this disposable role a GUI confirmation always fails.
        # scenario_stock_rights covers the unmodified concierge, including its creation rights.
        role = Path(ROOT, 'modules/roles/.roles/concierge.md').read_text(encoding='utf-8')
        gate = 'assert: gui.user_confirmed'
        self.assertIn(gate, role)
        role = role.replace('name: concierge\n', 'name: desk_test\n', 1).replace(gate, 'assert: const.false')
        script = (example / 'script.ty').read_text(encoding='utf-8')
        config = ('name = "team_delivery"\ntimeout_sec = 180\n[root]\nkind = "agent"\nrole = "desk_test"\n'
                  '[expect]\nfiles = ["delivery.zip"]\nlast_answer_contains = "TEAM DELIVERED"')
        approved = (example / 'workdir/brief.txt').read_text(encoding='utf-8')
        obsolete = 'An obsolete red sample.'
        scenario = self.scenario('team_delivery', config, script, {
            'roles/desk_test.md': role, 'workdir/first/brief.txt': approved, 'workdir/second/brief.txt': obsolete})
        answer = await self.run_scenario(scenario)
        folder, = map(Path, self.run_folders('team_delivery'))
        self.assertIn('**Outcome:** passed', answer, (folder / 'conversation.md').read_text()[-2500:])
        self.assertIn('TEAM DELIVERED with the revised title requested by the human.', answer)
        self.check_delivery(folder / 'workdir', approved, obsolete)

    def check_delivery(self, work, approved, obsolete):
        recording, = (p for p in (work / 'recordings').iterdir() if p.is_dir())
        state = trace_kit().build(str(recording))
        tokens = body_tokens(str(recording))
        agents = sorted((a for a in (*state.acts.values(), *state.dead.values()) if a.kind == 'agent'),
                        key=lambda a: a.created)
        desk, lead, team, artist, editor, reviewer = agents

        def files(agent):
            return [c for m in agent.feed for c in m.chunks if c.text is None]

        def body(c):
            return (recording / 'bodies' / f'{tokens[c.id]}.body').read_bytes()

        def feed(agent):
            return '\n'.join(m.text() for m in agent.feed)

        # Do not index by visible name. Each pair has identical names but different contents.
        first, second, result = files(desk)
        self.assertNotEqual(first.id, second.id)
        self.assertEqual([body(c).decode().splitlines() for c in (first, second)],
                         [approved.splitlines(), obsolete.splitlines()])
        for agent in (lead, team, artist, editor):
            self.assertEqual([c.id for c in files(agent) if c.ext == 'txt'], [first.id])
        _, draft, revised, returned = files(artist)
        self.assertNotEqual(draft.id, revised.id)
        self.assertEqual(returned.id, revised.id)
        self.assertEqual(struct.unpack('>II', body(draft)[16:24]), (13, 7))
        self.assertEqual(struct.unpack('>II', body(revised)[16:24]), (23, 11))
        self.assertEqual([c.id for c in files(editor) if c.ext == 'png'], [draft.id, revised.id])
        self.assertEqual([c.id for c in files(team) if c.ext == 'png'], [draft.id, revised.id, revised.id])
        self.assertIn('Preview only.', feed(editor))
        self.assertIn('Here is the swatch.', feed(editor))
        self.assertNotIn('Before the link', feed(editor))
        self.assertNotIn('After the link', feed(editor))
        self.assertEqual(feed(artist).count('launch of tool `send_message` refused'), 2)
        self.assertIn('Waiting for the swatch.', feed(editor))
        self.assertIn('may not write any more', feed(team))
        self.assertIn('two files would get the same name', feed(lead))
        self.assertIn('2 files checked, all intact', feed(lead))
        self.assertFalse(any(work.rglob('*.png')), 'the pictures must travel in the feeds')
        for agent in agents[1:]:
            self.assertIsNotNone(agent.dead)
            calls = [m.text() for m in agent.feed if m.author == agent.id and '\ntool: finish_task\n' in m.text()]
            self.assertEqual(len(calls), 1)
            if agent is not artist:
                self.assertIn('requested by the human', calls[0])
        for agent in (lead, team, editor):
            # The artist already finished before the editor used the accepted artwork.
            self.assertLess(artist.dead, agent.dead)
        self.assertEqual([c.id for c in files(lead) if c.ext == 'zip'], [result.id, result.id])
        self.assertEqual([c.id for c in files(lead) if c.ext == 'png'], [revised.id])
        proof, = files(reviewer)
        self.assertEqual([c.id for c in files(lead) if c.ext == 'pptx'], [proof.id])
        data = (work / 'delivery.zip').read_bytes()
        self.assertEqual(data, body(result))
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            self.assertEqual(package.namelist(), ['guide.pptx', 'art/swatch.png'])
            self.assertIsNone(package.testzip())
            self.assertEqual(package.read('art/swatch.png'), body(revised))
            deck = package.read('guide.pptx')
            self.assertEqual(deck, body(proof))
        with zipfile.ZipFile(io.BytesIO(deck)) as slides:
            self.assertIsNone(slides.testzip())
            text = slides.read('ppt/slides/slide1.xml')
            self.assertIn(b'Harbour at dusk', text)
            self.assertNotIn(b'Harbour guide', text)
            image, = [name for name in slides.namelist() if name.startswith('ppt/media/')]
            self.assertEqual(slides.read(image), body(revised))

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
        if "attach_" in line and "{extension}" in line:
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
