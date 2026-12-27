# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""File-runner scenarios with checks against the actual recorded feeds and bodies."""
import io
import os
from pathlib import Path
import shutil
import wave
from xml.etree import ElementTree as ET
import zipfile

from kernel.serialization.structural.kinds import LABEL_BINARY_CHUNK_BODY_REF, LABEL_BODY
from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase, trace_kit


def write(name, source):
    return (f'tool: write_file\npath: temp/{name}.py\nmode: text\ntext: |\n  '
            + source.strip().replace('\n', '\n  '))


def run(name, packages):
    return f'tool: run_python_file\npath: temp/{name}.py\npackages: {packages}'


def load(skill):
    return 'tool: load_skill\nskill_name: ' + skill


def messages(activity, key):
    return [m for m in activity.feed if any(k[1] == key for k in m.meta)]


def files(activity, key='answer'):
    return [c for m in messages(activity, key) for c in m.chunks if c.text is None]


BOOK = '''import openpyxl, qrcode
from openpyxl.worksheet.datavalidation import DataValidation
b = openpyxl.Workbook()
b.active["B7"] = 125
v = DataValidation(type="list", formula1='"y,n"')
b.active.add_data_validation(v)
# select cells
q = qrcode.make("roundtrip", box_size=3)
publish_result(q, b, q, sep="", end="")
"book-marker"'''

MIXED = '''import docx, qrcode
doc = docx.Document()
doc.add_paragraph("Sent from a live object")
plot = plt.figure(figsize=(2, 1))
plt.plot([1, 2], [3, 5])
code = qrcode.make("verified")
print(plot, end="")
publish_result(doc, plot, code, sep="", end="")
"mixed-marker"'''

MEDIA = '''import av
for channel in ["video", "audio"]:
    opt = {channel: 0}
    with av.open("clip.mkv") as container:
        n = 0
        for f in container.decode(**opt):
            if n == 0:
                publish_result(f, end="")
            else:
                second = f.to_png() if channel == "video" else f.to_wav()
                break
            n += 1
    with av.open("clip.mkv") as control:
        n = 0
        for f in control.decode(**opt):
            if n == 1:
                assert second == (f.to_png() if channel == "video" else f.to_wav())
                break
            n += 1
"continued-marker"'''

PACK = '''import zipfile
z = zipfile.ZipFile(None, "w", zipfile.ZIP_DEFLATED)
z.writestr("a", "A")
publish_result(z, end="")
z.writestr("b", "B")
publish_result(z, end="")
z.getvalue()
publish_result(z, end="")
"packed-marker"'''

CHECK = '''import zipfile
counts = []
for item in attachments:
    with zipfile.ZipFile(item["path"]) as z:
        assert z.read("a") == b"A"
        if "b" in z.namelist():
            assert z.read("b") == b"B"
        counts.append(len(z.namelist()))
assert sorted(counts) == [1,2,2]
"reopened-marker"'''


def body_tokens(folder):
    """Body numbers are local to each frame. The recording uses stable tokens for files."""
    kit = trace_kit()
    found = {}
    for frame in kit.frames(folder):
        _, records = kit.records(frame)
        table = {r.fields[1]: r.fields[2] for r in records if r.label == LABEL_BODY}
        if not table:
            continue
        pending = list(records)
        while pending:
            item = pending.pop()
            if isinstance(item, kit.Record):
                if item.label == LABEL_BINARY_CHUNK_BODY_REF:
                    found[item.fields[1]] = table[item.fields[5]]
                elif item.label != LABEL_BODY:
                    pending.extend(item.fields)
            elif isinstance(item, (list, tuple)):
                pending.extend(item)
            elif isinstance(item, dict):
                pending.extend(item.values())
    return found


class ReturnableSmoke(SmokeStandCase):
    async def recorded(self, name, role, steps, video=False):
        config = f'''name = "{name}"
timeout_sec = 300
[root]
kind = "agent"
role = "{role}"
[expect]
last_answer_contains = "OUTPUT CHECK"
'''
        script = f'''def agent(request):
    steps = {steps!r}
    n = request.count("SNAPSTEP ")
    if n < len(steps):
        if "path: temp/check.py" in steps[n] and steps[n].startswith("tool: run_python_file"):
            ids = []
            for part in request.split("attach_")[1:]:
                tail = part.split(".zip")[0]
                if ".zip" in part and " " not in tail and "\\n" not in tail:
                    ids.append("attach_" + tail + ".zip")
            steps[n] += "\\nattachments: [" + ", ".join(ids) + "]"
        return "SNAPSTEP " + str(n) + "\\n" + steps[n]
    return "OUTPUT CHECK"

def human(conversation):
    if conversation == "":
        return "Prepare and verify the requested files."
    if "OUTPUT CHECK" in conversation:
        return "CLOSE"
    return "WAIT"
'''
        folder = Path(self.scenario(name, config, script))
        (folder / 'workdir' / 'temp').mkdir(parents=True)
        if video:
            shutil.copyfile(Path(ROOT) / 'tests/stand/video_audio/golden/video.mkv',
                            folder / 'workdir/clip.mkv')
        answer = await self.run_scenario(str(folder))
        run_dir, = map(Path, self.run_folders(name))
        if keep := os.environ.get('FMAOS_SMOKE_KEEP'):
            shutil.copytree(run_dir, Path(keep) / run_dir.name)
        self.assertIn('passed', answer, answer[:500])
        self.work = run_dir / 'workdir'
        self.recording, = (p for p in (self.work / 'recordings').iterdir() if p.is_dir())
        self.tokens = body_tokens(self.recording)
        state = trace_kit().build(str(self.recording))
        acts = [*state.acts.values(), *state.dead.values()]
        self.runners = sorted([a for a in acts if a.tool == 'run_python'], key=lambda a: a.created)
        self.wrappers = sorted([a for a in acts if a.tool == 'run_python_file'], key=lambda a: a.created)
        agent, = [a for a in acts if a.kind == 'agent']
        self.agent_text = '\n'.join(m.text() for m in messages(agent, 'answer'))
        self.assertEqual(len(self.runners), sum(s.startswith('tool: run_python_file') for s in steps))
        self.assertEqual(len(self.wrappers), len(self.runners))
        received = files(agent)
        self.assertEqual(len({c.id for c in received}), len(received))
        self.assertEqual([c.id for c in received], [c.id for a in self.wrappers for c in files(a)])
        issued = [c.id for a in self.runners for c in files(a, 'forward_group')]
        self.assertEqual([c.id for c in received], issued)
        return received

    def body(self, chunk):
        data = (self.recording / 'bodies' / f'{self.tokens[chunk.id]}.body').read_bytes()
        self.assertEqual(len(data), chunk.size)
        return data

    async def test_correction_and_mixed_output(self):
        book = run('book', 'Documents; Codes')
        steps = [load('documents-making'), write('book', BOOK), book,
                 'tool: read_file_lines\npath: temp/book.py\nfrom_line: 7\nto_line: 7\nline_numbers: false',
                 'tool: apply_diff\npath: temp/book.py\ndiff: |\n  <<<<<<< SEARCH\n  # select cells\n  =======\n  v.add("B7")\n  >>>>>>> REPLACE',
                 book, write('mixed', MIXED), run('mixed', 'Documents; Matplotlib; Codes')]
        chunks = await self.recorded('live_office', 'documents.editor', steps)
        self.assertIn('validation has no cells', self.agent_text)
        self.assertIn('mixed-marker', self.agent_text)
        self.assertEqual([c.ext for c in chunks], ['png', 'png', 'png', 'xlsx', 'png', 'docx', 'png', 'png'])
        self.assertEqual(self.body(chunks[0]), self.body(chunks[1]))
        self.assertIn('v.add("B7")', (self.work / 'temp/book.py').read_text(encoding='utf-8'))
        with zipfile.ZipFile(io.BytesIO(self.body(chunks[3]))) as book:
            sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(sheet.find('.//{*}c[@r="B7"]/{*}v').text, '125')
        with zipfile.ZipFile(io.BytesIO(self.body(chunks[5]))) as doc:
            self.assertIn(b'Sent from a live object', doc.read('word/document.xml'))
        preview, = files(self.runners[-1], 'no_forward')
        doc, plot, qr = files(self.runners[-1], 'forward_group')
        self.assertNotIn(preview.id, [c.id for c in chunks])
        self.assertEqual(self.body(preview), self.body(plot))
        self.assertEqual([c.id for c in chunks[-3:]], [doc.id, plot.id, qr.id])

    async def test_media_and_archives(self):
        steps = [load('files'), load('video-audio-basics'), load('archives-basics'),
                 write('media', MEDIA), run('media', 'PyAV'),
                 write('pack', PACK), run('pack', 'Archives'), write('check', CHECK), run('check', 'Archives')]
        chunks = await self.recorded('live_media', 'video_audio.editor', steps, video=True)
        self.assertIn('continued-marker', self.agent_text)
        self.assertIn('reopened-marker', self.agent_text)
        self.assertEqual([c.ext for c in chunks], ['png', 'wav', 'zip', 'zip', 'zip'])
        self.assertTrue(self.body(chunks[0]).startswith(b'\x89PNG\r\n\x1a\n'))
        with wave.open(io.BytesIO(self.body(chunks[1]))) as audio:
            self.assertGreater(audio.getnframes(), 0)
        for c, names in zip(chunks[2:], [['a'], ['a', 'b'], ['a', 'b']]):
            with zipfile.ZipFile(io.BytesIO(self.body(c))) as z:
                self.assertEqual(z.namelist(), names)
                for name in names:
                    self.assertEqual(z.read(name), name.upper().encode())
        self.assertEqual(self.body(chunks[-2]), self.body(chunks[-1]))
