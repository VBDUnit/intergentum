# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Работа с документом из роли через навыки и распознаватель."""
import importlib
import io
import os
import zipfile
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from tests._support import world
from tests.stand.documents.test_tools import _positioned_pdf
from tests.stand.skills._support import COPIES, SkillsStandCase, as_module


class DocumentWorkflowTest(SkillsStandCase):
    COPIES = COPIES + ('documents', 'basic_tools', 'typhon_light', 'typhon_heavy', 'safe_shell', 'images', 'forwarding')

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # These cases exercise the explicitly enabled path-compatibility workflow.
        importlib.import_module('modules.recognizer.state').SETTINGS.attachments.allow_paths_instead_of_chunks = True
        packages = importlib.import_module('modules.typhon_heavy.state')
        self.assertTrue(await self.wait_for(lambda: packages.CATALOG is not None, seconds=60))

    async def _role(self, name):
        self.allow_loud('roles.unknown_tool_in_role', 'roles.grouping_overflow')
        agent = self.agent()
        await self.call_module_async('roles', 'roles_set', agent, name)
        return agent

    async def _load(self, agent, name):
        self.assertTrue(self.allowed(agent, 'load_skill', {'skill_name': name}), name)
        out = await self.tool(agent, 'load_skill', (('skill_name', name),))
        self.assertIn(f'Skill {name} loaded', out.text)

    def _post(self, agent, *chunks, author):
        with as_module('tester'):
            self.acts.kernel_add_message_atomic(agent, Message(chunks, author=author))

    def _answers(self, agent):
        feed = self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages
        answers = []
        for message in feed:
            meta = {key.name: value for key, value in message.meta}
            if meta.get('answer') and message.chunks:
                answers.append((meta.get('recognizer.tool'), message.chunks))
        return answers

    async def _say(self, agent, call, *expected_tools):
        before = len(self._answers(agent))
        self._post(agent, TextChunk(call), author=agent)
        self.assertTrue(await self.wait_for(lambda: len(self._answers(agent)) >= before + len(expected_tools)))
        answers = self._answers(agent)[before:]
        self.assertEqual(tuple(tool for tool, _chunks in answers), expected_tools, answers)
        return [chunks for _tool, chunks in answers]

    async def _checked(self, agent, name, arguments):
        check = importlib.import_module('modules.recognizer.launch.check')
        api = importlib.import_module('modules.recognizer.public.api')
        context = importlib.import_module('modules.recognizer.state').CTX
        with as_module('recognizer'):
            _, verdict = api._verdict(context, agent, name)
            self.assertTrue(verdict.allowed, verdict)
            link = check.CheckLink(name, arguments, check.refs_of(verdict.rights),
                                   check.defaults_of(context, name, arguments))
            launch_check = check.make(context, (link,))
        activity = self.launch(self.kernel, agent, name, arguments, launch_check=launch_check)
        await self.wait_gone(self.kernel, activity)
        message = self._last.get(activity)
        return () if message is None else message.chunks_non_atomic()

    def _example(self, path, title, language='python'):
        """Find the published example by section, independently of other recipes or their order."""
        markdown = importlib.import_module('modules.files.markdown')
        lines = path.read_text(encoding='utf-8').split('\n')
        headings = markdown.headings(lines)
        matches = [h for h in headings if h.text == title]
        self.assertEqual(len(matches), 1, (path, title))
        heading = matches[0]
        # A subsection can have an independent recipe with the same language.
        end = next((h.line for h in headings if h.line > heading.line), len(lines))
        section = lines[heading.line + heading.height:end]
        marker = '```' + language
        self.assertEqual(section.count(marker), 1, (path, title, marker))
        body = section[section.index(marker) + 1:]
        self.assertIn('```', body, (path, title))
        return '\n'.join(body[:body.index('```')])

    async def test_editor_receives_complete_references_with_default_read_limit(self):
        textfile = importlib.import_module('modules.files.tools.textfile')
        numbers = importlib.import_module('modules.files.state').SETTINGS.tools.read_line_numbers
        for skill in ('documents-making', 'documents-design'):
            agent = await self._role('documents.editor')
            await self._load(agent, skill)
            root = Path(self.catalog().find(skill).folder)
            guide = (root / 'SKILL.md').read_text(encoding='utf-8')
            references = sorted((root / 'references').glob('*.md'))
            self.assertTrue(references, skill)
            for path in references:
                with self.subTest(skill=skill, reference=path.name):
                    self.assertIn('references/' + path.name, guide)
                    # The automatic skill-folder grant only requires the path.
                    chunks = await self._checked(agent, 'read_file', (('path', str(path)),))
                    reply = ''.join(c.text for c in chunks if isinstance(c, TextChunk))
                    lines = textfile.split_lines(path.read_text(encoding='utf-8'))
                    expected = textfile.numbered(lines, 1, numbers)
                    self.assertTrue(expected and expected in reply, (path.name, len(expected), reply[-180:]))

    async def test_layout_examples_from_the_editor_skill(self):
        agent = await self._role('documents.editor')
        for skill in ('documents-making', 'documents-design', 'color-and-light', 'files'):
            await self._load(agent, skill)
        folder = Path(self.catalog().find('documents-making').folder) / 'references'
        for ext, title in (('pptx', 'A finding followed by a comparison'),
                           ('xlsx', 'Make a working comparison sheet')):
            with self.subTest(format=ext):
                reference = folder / f'{ext}-layout.md'
                script = self._example(reference, title)
                read = await self._checked(agent, 'read_file', (('path', str(reference)), ('line_numbers', 'false')))
                self.assertIn(script, ''.join(c.text for c in read if isinstance(c, TextChunk)))
                source = os.path.join(self.workspace, f'{ext}.py')
                world.write_bytes(source, script.encode())
                args = (('path', source), ('packages', 'Documents'), ('context', 'Make the visitor comparison'))
                if ext == 'xlsx':
                    args += (('paths', 'visits.xlsx rw'),)
                chunks = await self._checked(agent, 'run_python_file', args)
                outputs = [c for c in chunks if isinstance(c, BinaryChunk)]
                self.assertEqual(len(outputs), 1, [c.text for c in chunks if isinstance(c, TextChunk)])
                document = outputs[0]
                self.assertEqual(document.extension, ext)
                if ext == 'xlsx':
                    self.assertEqual(document.visible_name, 'visits.xlsx')
                    self.assertEqual(world.read_bytes(Path(self.workspace, 'visits.xlsx')), await document.read_all_async())
                else:
                    self.assertFalse(world.exists(Path(self.workspace, 'visits.pptx')))
                with zipfile.ZipFile(io.BytesIO(await document.read_all_async())) as book:
                    self.assertIsNone(book.testzip())
                    if ext == 'pptx':
                        self.assertIn(b'+25 %', book.read('ppt/slides/slide1.xml'))
                        slide = book.read('ppt/slides/slide2.xml')
                        self.assertIn('Выходные'.encode(), slide)
                        self.assertIn(b'006963', slide.upper())
                    else:
                        sheet = book.read('xl/worksheets/sheet1.xml')
                        for value in (b'SUM(B2:B3)', b'C3-B3', b'B2', b'400'):
                            self.assertIn(value, sheet)
                        self.assertIn(b'FF142B45', book.read('xl/styles.xml').upper())
                self._post(agent, document, author=self.root)
                for page in (('1', '2') if ext == 'pptx' else ('1',)):
                    pages = await self._checked(agent, 'render_page', (('file_path', (document,)), ('page', page)))
                    self.assertTrue(any(isinstance(c, BinaryChunk) for c in pages), pages)

    async def test_design_guidance_for_review_and_consultation(self):
        for role in ('reviewer', 'consultant'):
            agent = await self._role(role)
            for skill in ('documents-design', 'color-and-light'):
                await self._load(agent, skill)
            self.assertEqual(self.allowed(agent, 'load_skill', {'skill_name': 'documents-making'}),
                             role == 'consultant')
            self.assertFalse(self.allowed(agent, 'create_document', {'format': 'docx', 'content': 'sample'}))
            folder = Path(self.catalog().find('documents-design').folder) / 'references'
            for topic in ('publications', 'presentations', 'spreadsheets', 'data-visualization'):
                path = str(folder / (topic + '.md'))
                chunks = await self._checked(agent, 'read_file', (('path', path),))
                self.assertTrue(any(isinstance(c, TextChunk) and 'SPDX-License-Identifier' in c.text
                                    for c in chunks), (role, topic, chunks))

    async def test_editor_can_generate_qr_with_either_skill(self):
        for skill in ('documents-qr', 'documents-making'):
            with self.subTest(skill=skill):
                agent = await self._role('documents.editor')
                await self._load(agent, skill)
                result, = await self._say(agent, 'tool: generate_qr\ndata: https://example.org/report',
                                          'generate_qr')
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0].type_hint, 'image/svg+xml')

    async def test_layout_check_by_path_with_each_document_skill(self):
        world.write_bytes(os.path.join(self.workspace, 'pages.pdf'), _positioned_pdf())
        for role, skill in (('reviewer', 'documents-reading'), ('documents.editor', 'documents-making')):
            with self.subTest(skill=skill):
                agent = await self._role(role)
                await self._load(agent, skill)
                _, result = await self._say(agent, 'tool: render_page\nfile_path: ./pages.pdf\npage: 2\nformat: layout',
                                            'read_binary_file', 'render_page')
                self.assertEqual(len(result), 1)
                self.assertIsInstance(result[0], TextChunk)
                self.assertIn('PDF · page 2', result[0].text)

    async def test_editor_merges_pdf_and_reads_text_data_using_documents(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        source = os.path.join(self.workspace, 'report.pdf')
        output = os.path.join(self.workspace, 'selection.pdf')
        data = os.path.join(self.workspace, 'entries.dat')
        script_path = os.path.join(self.workspace, 'selection.py')
        world.write_bytes(source, _positioned_pdf())
        world.write_bytes(data, b'Page,Subject\nSecond,Review\n')
        script = f"""from markitdown import MarkItDown
from pypdf import PdfReader, PdfWriter
table = MarkItDown().convert_local({data!r}, file_extension=".csv").text_content
assert "| Second | Review |" in table
w = PdfWriter()
w.append({source!r}, pages=[1], outline_item="Review")
w.merge(0, {source!r}, pages=[0], import_outline=False)
w.write({output!r})
pages = PdfReader({output!r}).pages
assert len(pages) == 2 and pages[0].extract_text() != pages[1].extract_text()
publish_result("verified selection")
"""
        world.write_bytes(script_path, script.encode())
        chunks = await self._checked(agent, 'run_python_file', (
            ('path', script_path), ('packages', 'Documents'),
            ('paths', source + ' r\n' + data + ' r\n' + output + ' rw'),
            ('context', 'Assemble and verify selected pages')))
        self.assertIn('verified selection', ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)))

    async def test_editor_saves_chart_and_decodes_qr_with_document_skill(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        source = os.path.join(self.workspace, 'assets.py')
        chart = os.path.join(self.workspace, 'activity.svg')
        code = os.path.join(self.workspace, 'activity.png')
        script = f"""import matplotlib.pyplot as plt
import qrcode
from pyzbar.pyzbar import decode
fig, ax = plt.subplots()
series = ax.bar(["Mon", "Tue"], [12, 18])
ax.bar_label(series, labels=["first count", "second count"])
fig.savefig({chart!r})
qr = qrcode.QRCode()
qr.add_data("report-123456789012345", optimize=5)
qr.make_image().save({code!r})
assert decode({code!r})[0].data == b"report-123456789012345"
publish_result("verified assets")
"""
        world.write_bytes(source, script.encode())
        chunks = await self._checked(agent, 'run_python_file', (
            ('path', source), ('packages', 'Matplotlib;Codes'),
            ('paths', chart + ' w\n' + code + ' rw'), ('context', 'Prepare report assets')))
        self.assertIn('verified assets', ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)))
        self.assertIn(b'second count', world.read_bytes(chart))

    async def test_editor_saved_script_reopens_slide_geometry(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        source = os.path.join(self.workspace, 'geometry.py')
        target = os.path.join(self.workspace, 'slides.pptx')
        script = f"""from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor
deck = Presentation()
layout = deck.slide_layouts.get_by_name(deck.slide_layouts[0].name)
slide = deck.slides.add_slide(layout)
shape = slide.shapes.add_textbox(Pt(10), Pt(10), Pt(100), Pt(40))
shape.text = "Color"
run = shape.text_frame.paragraphs[0].runs[0]
run.font.size = Pt(16)
run.font.color.rgb = RGBColor(17, 34, 51)
shape.text_frame.fit_text("Arial", max_size=16, italic=True)
deck.save({target!r})
shape = Presentation({target!r}).slides[0].shapes[-1]
font = shape.text_frame.paragraphs[0].runs[0].font
assert shape.width.pt == 100 and font.size.emu == 203200
assert str(font.color.rgb) == "112233" and font.italic and font.name == "Arial"
publish_result("checked geometry")
"""
        world.write_bytes(source, script.encode())
        chunks = await self._checked(agent, 'run_python_file', (('path', source), ('packages', 'Documents'),
                                     ('context', 'Create and verify the slide'), ('paths', target + ' rw')))
        self.assertIn('checked geometry', ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)))

    async def test_document_skills_can_read_every_granted_package_section(self):
        catalog = importlib.import_module('modules.typhon_heavy.state').CATALOG
        for role, skill, names in (
            ('documents.editor', 'documents-making', ('Documents', 'Codes', 'Matplotlib')),
            ('reviewer', 'documents-reading', ('Documents', 'Codes')),
        ):
            agent = await self._role(role)
            await self._load(agent, skill)
            for name in names:
                package = catalog.find(name)
                self.assertIsNotNone(package, name)
                self.assertEqual(dict(package.groups).keys(), dict(package.group_prompts).keys())
                for section, prompt in ((None, package.prompt), *package.group_prompts):
                    with self.subTest(role=role, package=name, section=section):
                        args = [('package', name), ('context', 'Read package documentation')]
                        if section is not None:
                            args.append(('section', section))
                        chunks = await self._checked(agent, 'describe_package', tuple(args))
                        self.assertTrue(prompt)
                        self.assertEqual(''.join(c.text for c in chunks), prompt)

    async def test_editor_revises_published_workbook_from_selected_version(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        chunks = await self._checked(agent, 'describe_package', (
            ('package', 'Documents'), ('section', 'xlsx_more'), ('context', 'Check workbook editing support')))
        help_text = ''.join(c.text for c in chunks)
        for word in ('add_table', 'TableStyleInfo', 'add_data_validation', 'move_range', 'NamedStyle', 'Comment'):
            self.assertIn(word, help_text)
        ref = Path(self.catalog().find('documents-making').folder) / 'references' / 'xlsx-table.md'
        script = self._example(ref, 'Add a native Excel table and a list of allowed values')
        with as_module('tester'):
            call = self.kernel.kernel_generate_tool_call_text_atomic('run_python', (
                ('script', script), ('packages', 'Documents'), ('paths', 'stock.xlsx rw'), ('context', 'Check the stock workbook')))
        chunks, = await self._say(agent, call, 'run_python')
        self.assertIn('checked Ready', ''.join(c.text for c in chunks if isinstance(c, TextChunk)))
        original, = [c for c in chunks if isinstance(c, BinaryChunk)]

        async def change(source, address, text):
            chunks, = await self._say(
                agent, f'tool: edit_document\nfile_path: {source.attachment_reference}\n'
                f'at: Stock!{address}\ncontent: {text}', 'edit_document')
            self.assertIsInstance(chunks[-1], BinaryChunk, chunks)
            return chunks[-1]

        draft = await change(original, 'B2', 'Ordered')
        revised = await change(original, 'A2', 'Cards')
        engine = importlib.import_module('modules.documents.engine')
        for part, values in ((original, ('Paper', 'Ready')), (draft, ('Paper', 'Ordered')),
                             (revised, ('Cards', 'Ready'))):
            data = await part.read_all_async()
            book = engine.open_viz(data).edit
            self.assertEqual(tuple(book.get_cell('Stock', key) for key in ('A2', 'B2')), values)
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                self.assertIn(b'Inventory', package.read('xl/tables/table1.xml'))
                self.assertIn(b'B2:B20', package.read('xl/worksheets/sheet1.xml'))

    async def test_editor_runs_making_and_layout_examples_as_published(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        root = Path(self.catalog().find('documents-making').folder)
        engine = importlib.import_module('modules.documents.engine')

        def attach(data, ext, mime):
            with as_module('tester'):
                chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                    data, extension=ext, type_hint=mime)
            self._post(agent, chunk, author=self.root)
            return chunk.attachment_reference

        async def run(name, script, **arguments):
            path = os.path.join(self.workspace, name + '.py')
            world.write_bytes(path, script.encode())
            with as_module('tester'):
                call = self.kernel.kernel_generate_tool_call_text_atomic('run_python_file', (
                    ('path', path), ('packages', 'Documents'), ('context', 'Check the published example'),
                    *arguments.items()))
            chunks, = await self._say(agent, call, 'run_python_file')
            outputs = [c for c in chunks if isinstance(c, BinaryChunk)]
            self.assertEqual(len(outputs), 1, ''.join(c.text for c in chunks if isinstance(c, TextChunk)))
            return await outputs[0].read_all_async()

        word = root / 'references' / 'docx-layout.md'
        slides = root / 'references' / 'pptx-layout.md'
        cells = self._example(root / 'SKILL.md', 'Revise a saved version')
        canvas = self._example(root / 'SKILL.md', 'Editable diagrams in Word and Excel')
        sample = self._example(word, 'Try a new report on one page')
        spacing = self._example(word, 'Revise paragraph spacing')
        layout = self._example(word, 'Revise an existing Word file from a script')
        elbow = self._example(slides, 'Connecting shapes')
        picture = self._example(slides, 'Slide with an image')
        file = engine.create('<workbook><sheet name="Sales"><p>Base</p></sheet></workbook>',
                             markup='html', to='xlsx')
        source = attach(file, 'xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        data = await run('cells', cells, attachments=source)
        book = engine.open_viz(data).edit
        self.assertEqual([book.get_cell('Sales', cell) for cell in ('A1', 'B7', 'B8')], ['Base', 125, 140])
        data = await run('word', sample, paths='report-sample.docx rw')
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            self.assertIn(b'Delivery update', package.read('word/document.xml'))
        setup = """from docx import Document
doc = Document()
for i in range(30):
    doc.add_paragraph("Paragraph " + str(i))
source_path = "initial.docx"
output_path = "spaced.docx"
doc.save(source_path)
"""
        data = await run('spacing', setup + spacing, paths='initial.docx rw')
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            self.assertEqual(package.read('word/document.xml').count(b'w:line="312"'), 9)
        result = await run('layout', setup + 'source = source_path\noutput = output_path\n' + layout,
                           paths='initial.docx rw\nspaced.docx rw')
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            self.assertIn(b'Reviewed', package.read('word/document.xml'))
        # The YAML recipe copies the same attachment bytes to the workspace.
        report = attach(result, 'docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
        call = self._example(root / 'SKILL.md', 'Making documents', 'yaml')
        await self._say(agent, call.replace('<full attachment ID>', report), 'write_file')
        self.assertEqual(world.read_bytes(os.path.join(self.workspace, 'report.docx')), result)
        result = await run('canvas', 'from docx import Document\ndoc = Document()\n' + canvas +
                           '\npublish_result(doc)')
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            self.assertIn(b'bentConnector3', package.read('word/document.xml'))
        result = await run('elbow', 'from pptx import Presentation\np = Presentation()\n'
                           'slide = p.slides.add_slide(p.slide_layouts[6])\n' + elbow +
                           '\npublish_result(p)')
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            self.assertIn(b'bentConnector3', package.read('ppt/slides/slide1.xml'))
        png = engine.svg_to_png('<svg xmlns="http://www.w3.org/2000/svg" width="60" height="30">'
                                '<rect width="60" height="30" fill="blue"/></svg>', 60)
        image = attach(png, 'png', 'image/png')
        result = await run('picture', picture, attachments=image, inputs='image_id: ' + image)
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            self.assertIn(b'Delivery routes', package.read('ppt/slides/slide1.xml'))
            import posixpath
            from xml.etree import ElementTree as ET
            slide = ET.fromstring(package.read('ppt/slides/slide1.xml'))
            blip = slide.find('.//{*}pic/{*}blipFill/{*}blip')
            rid = blip.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
            links = ET.fromstring(package.read('ppt/slides/_rels/slide1.xml.rels'))
            image, = [link for link in links if link.get('Id') == rid and link.get('Type').endswith('/image')]
            target = posixpath.normpath(posixpath.join('ppt/slides', image.get('Target'))).lstrip('/')
            self.assertEqual(package.read(target), png)

    async def test_editor_edits_diagrams_with_published_recipes(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        help_chunks = await self._checked(agent, 'describe_package', (('package', 'Documents'),
                                     ('section', 'office_lines'), ('context', 'Find drawing line properties')))
        help_text = ''.join(c.text for c in help_chunks)
        for word in ("line.reset('dash')", 'compound', 'custom_dash', 'tail_end', 'miter_limit'):
            self.assertIn(word, help_text)
        ref = Path(self.catalog().find('documents-making').folder) / 'references' / 'office-lines.md'

        async def run(script):
            with as_module('tester'):
                call = self.kernel.kernel_generate_tool_call_text_atomic('run_python', (
                    ('script', script), ('packages', 'Documents'), ('context', 'Edit diagram and verify after saving'),
                    ('paths', self.workspace + ' rw')))
            result, = await self._say(agent, call, 'run_python')
            return ''.join(c.text for c in result)

        paths = [os.path.join(self.workspace, 'diagram.' + ext) for ext in ('pptx', 'docx', 'xlsx')]
        result = await run(f"""
from docx import Document
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR
from openpyxl import Workbook
deck = Presentation()
slide = deck.slides.add_slide(deck.slide_layouts[6])
slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 0, 0, 2000000, 1500000)
deck.save({paths[0]!r})
doc = Document()
book = Workbook()
for shapes in [doc.add_drawing_canvas(4000000,3000000), book.active.drawing_shapes]:
    shapes.add_connector('bentConnector3', 0, 0, 2000000, 1500000)
doc.save({paths[1]!r})
book.save({paths[2]!r})
"Created"
""")
        self.assertIn('Created', result)
        for source, title in zip(paths, ('PowerPoint', 'Word', 'Excel'), strict=True):
            with self.subTest(source=source):
                output = os.path.join(self.workspace, 'edited' + os.path.splitext(source)[1])
                script = f'source={source!r}\noutput={output!r}\n' + self._example(ref, title)
                self.assertIn('Verified', await run(script))

    async def test_roles_follow_office_xml_help_and_reopen_the_edit(self):
        engine = importlib.import_module('modules.documents.engine')
        source = os.path.join(self.workspace, 'meeting notes.docx')
        target = os.path.join(self.workspace, 'approved.docx')
        world.write_bytes(source, engine.create('Draft', to='docx'))
        writer = await self._role('documents.editor')
        await self._load(writer, 'documents-making')
        help_chunks = await self._checked(writer, 'describe_package', (('package', 'Documents'),
                                           ('section', 'office_xml'), ('context', 'Find the low-level Word operations')))
        help_text = ''.join(chunk.text for chunk in help_chunks)
        for word in ('OxmlElement', 'get_or_add_rPr', 'related_part', 'border_side'):
            self.assertIn(word, help_text)
        layout = await self._checked(writer, 'describe_package', (('package', 'Documents'),
                                     ('section', 'docx_layout'), ('context', 'Find the layout recipe')))
        self.assertIn('get_or_add_pPr().get_or_add_pBdr().border_side', ''.join(chunk.text for chunk in layout))
        script = f"""from docx import Document
from docx.oxml import OxmlElement
d = Document({source!r})
r = d.paragraphs[0].runs[0]
r.element.get_or_add_rPr().append(OxmlElement('w:b'))
d.save({target!r})
"Saved"
"""
        result = await self._checked(writer, 'run_python', (('script', script), ('packages', 'Documents'),
                                     ('context', 'Emphasize the existing text'), ('paths', source + ' r\n' + target + ' w')))
        self.assertIn('Saved', ''.join(chunk.text for chunk in result))
        reviewer = await self._role('reviewer')
        await self._load(reviewer, 'documents-reading')
        script = f"""import docx.oxml.ns
d = docx.Document({target!r})
r = d.paragraphs[0].runs[0]
' '.join([r.text, str(r.bold), r.element.find(docx.oxml.ns.qn('w:rPr')).partname])
"""
        result = await self._checked(reviewer, 'run_python', (('script', script), ('packages', 'Documents'),
                                     ('context', 'Verify saved Word formatting'), ('paths', target + ' r')))
        self.assertIn('Draft True word/document.xml', ''.join(chunk.text for chunk in result))

    async def test_reviewer_exports_an_attachment_and_reads_its_section(self):
        agent = await self._role('reviewer')
        await self._load(agent, 'documents-reading')
        with as_module('tester'):
            original = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                _positioned_pdf(), extension='pdf', type_hint='application/pdf')
        self._post(agent, original, author=self.root)
        self.assertFalse(self.allowed(agent, 'convert_document', {'to': 'docx'}))
        attachments = await self._checked(agent, 'convert_document', (('file_path', (original,)), ('to', 'markdown')))
        self.assertEqual(len(attachments), 1, attachments)
        exported = attachments[0]
        self.assertTrue(exported.visible_name.endswith('.md'), exported.visible_name)
        self._post(agent, exported, author=self.root)

        path = f'/mnt/attachments_in_feed_as_files/{agent.value}/{exported.visible_name}'
        toc = await self._checked(agent, 'get_markdown_toc', (('path', path),))
        self.assertIn('# Page 2', ''.join(chunk.text for chunk in toc))
        section = await self._checked(agent, 'read_markdown_section', (('path', path), ('section', 'Page 3')))
        self.assertIn('Third page', ''.join(chunk.text for chunk in section))

    async def test_reviewer_reads_markdown_and_docx_by_path_with_one_skill(self):
        agent = await self._role('reviewer')
        await self._load(agent, 'documents-reading')
        markdown = '# Review notes\n\nThe balance is unchanged.\n'
        world.write_bytes(os.path.join(self.workspace, 'notes.md'), markdown.encode())
        text, = await self._say(agent, 'tool: read_file\npath: notes.md\nmode: text', 'read_file')
        self.assertIn('The balance is unchanged.', ''.join(chunk.text for chunk in text))

        docx = importlib.import_module('modules.documents.engine').create(markdown, to='docx')
        path = os.path.join(self.workspace, 'Записка к отчёту.docx')
        world.write_bytes(path, docx)
        binary, answer = await self._say(agent, f'tool: read_document\nfile_path: {path}',
                                         'read_binary_file', 'read_document')
        self.assertIsInstance(binary[0], BinaryChunk)
        self.assertIn('The balance is unchanged.', ''.join(chunk.text for chunk in answer))

    async def test_editor_converts_untyped_markdown_by_path_with_one_skill(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        for name, encoding, standard, margin in (
            ('Деловая записка.md', 'utf-8-sig', '', b'w:left="1134"'),
            ('Отчёт.txt', 'cp1251', '\nstandard: gost-7.32', b'w:left="1701"'),
        ):
            with self.subTest(encoding=encoding):
                world.write_bytes(os.path.join(self.workspace, name), '# Заголовок\n\nТекст с диска.'.encode(encoding))
                binary, result = await self._say(agent, f'tool: convert_document\nfile_path: ./{name}\nto: docx{standard}',
                                                 'read_binary_file', 'convert_document')
                self.assertIsInstance(binary[0], BinaryChunk)
                self.assertIsNone(binary[0].type_hint)
                self.assertIsInstance(result[0], BinaryChunk)
                with zipfile.ZipFile(io.BytesIO(await result[0].read_all_async())) as package:
                    xml = package.read('word/document.xml')
                    self.assertEqual('word/footer1.xml' in package.namelist(), bool(standard))
                self.assertIn(margin, xml)
                self.assertIn('Текст с диска.', xml.decode())
                self.assertNotIn('\ufeff', xml.decode())

    async def test_making_skill_appends_slide_by_path(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        engine = importlib.import_module('modules.documents.engine')
        source = engine.create('<presentation><slide><h1>Original</h1></slide></presentation>',
                               to='pptx', markup='html')
        world.write_bytes(os.path.join(self.workspace, 'deck.pptx'), source)
        _, result = await self._say(agent, 'tool: edit_document\nfile_path: ./deck.pptx\n'
                                    'at: add-slide:#2\ncontent: <h1>New title</h1>',
                                    'read_binary_file', 'edit_document')
        self.assertIsInstance(result[-1], BinaryChunk, result)
        with zipfile.ZipFile(io.BytesIO(await result[-1].read_all_async())) as package:
            self.assertIn(b'New title', package.read('ppt/slides/slide2.xml'))

    async def test_document_skills_use_explicit_access_modes_for_quoted_paths(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        engine = importlib.import_module('modules.documents.engine')
        original = engine.create('<workbook><sheet name="Base"><p>Budget</p></sheet></workbook>',
                                 to='xlsx', markup='html')
        source = Path(self.workspace, 'budget.xlsx')
        target = Path(self.workspace, 'my report.xlsx')
        world.write_bytes(source, original)
        guide = Path(self.catalog().find('documents-making').folder, 'SKILL.md')
        access = self._example(guide, 'Declaring file access', 'yaml')
        reply, = await self._say(agent, f'''tool: run_python
packages: Documents
context: Save an edited workbook
{access}
script: |-
  from openpyxl import load_workbook
  wb = load_workbook("budget.xlsx")
  wb.active["A1"] = "Report"
  wb.save("my report.xlsx")
  "saved"''', 'run_python')
        self.assertIn('saved', ''.join(chunk.text for chunk in reply if isinstance(chunk, TextChunk)))
        self.assertEqual(world.read_bytes(source), original)
        self.assertEqual(engine.open_viz(world.read_bytes(target)).edit.get_cell('Base', 'A1'), 'Report')

        reader = await self._role('reviewer')
        await self._load(reader, 'documents-reading')
        pdf = Path(self.workspace, 'my report.pdf')
        world.write_bytes(pdf, engine.create('Budget', to='pdf'))
        guide = Path(self.catalog().find('documents-reading').folder, 'SKILL.md')
        call = self._example(guide, 'Reading a working file', 'yaml').replace('<folder>', pdf.parent.as_posix())
        reply, = await self._say(reader, call, 'run_shell_command')
        self.assertIn('Budget', ''.join(chunk.text for chunk in reply if isinstance(chunk, TextChunk)))

    async def test_making_skill_appends_sheet_to_file_by_path(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        engine = importlib.import_module('modules.documents.engine')
        source = engine.create('<workbook><sheet name="Base"><p>Original</p></sheet></workbook>',
                               to='xlsx', markup='html')
        world.write_bytes(os.path.join(self.workspace, 'inventory.xlsx'), source)
        _, result = await self._say(agent, 'tool: edit_document\nfile_path: ./inventory.xlsx\n'
                                    'at: add-sheet:Stock\ncontent: <p>New label</p>',
                                    'read_binary_file', 'edit_document')
        self.assertIsInstance(result[-1], BinaryChunk, result)
        workbook = engine.open_viz(await result[-1].read_all_async()).edit
        self.assertEqual(workbook.get_cell('Base', 'A1'), 'Original')
        self.assertEqual(workbook.get_cell('Stock', 'A1'), 'New label')

    async def test_editor_can_attach_svg_by_its_file_name(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        name = 'Схема цеха.svg'
        source = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 8">'
                  b'<rect width="16" height="8" fill="#ba3300"/></svg>')
        world.write_bytes(os.path.join(self.workspace, name), source)
        imported, made = await self._say(
            agent, f'tool: create_document\nformat: docx\nobjects: ./{name}\ncontent: |\n  ![]({name})',
            'read_binary_file', 'create_document')
        self.assertEqual(imported[0].visible_name, name)
        self.assertIsInstance(made[0], BinaryChunk, made)
        with zipfile.ZipFile(io.BytesIO(await made[0].read_all_async())) as archive:
            self.assertTrue(archive.read('word/media/image1.png').startswith(b'\x89PNG'))
            self.assertIn(b'<w:drawing>', archive.read('word/document.xml'))

    async def test_editor_convert_checks_source_and_file_permission_separately(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        world.write_bytes(os.path.join(self.workspace, 'bad.md'), b'# text\x00with binary payload')
        outside = os.path.join(self.tmp_dir(), 'outside.md')
        world.write_bytes(outside, b'# Content outside the working directory\n')
        call = 'tool: convert_document\nfile_path: {}\nto: docx'
        binary, answer = await self._say(agent, call.format('./bad.md'), 'read_binary_file', 'convert_document')
        self.assertIsInstance(binary[0], BinaryChunk)
        self.assertIn('contains non-text bytes', ''.join(chunk.text for chunk in answer))

        refused, = await self._say(agent, call.format(outside), 'read_binary_file')
        self.assertTrue(all(isinstance(chunk, TextChunk) for chunk in refused))
        self.assertIn('constraint', ''.join(chunk.text for chunk in refused).casefold())

        settings = importlib.import_module('modules.recognizer.state').SETTINGS.attachments
        settings.allow_paths_instead_of_chunks = False
        world.write_bytes(os.path.join(self.workspace, 'unopened.md'), b'# A valid text source\n')
        refused, = await self._say(agent, call.format('./unopened.md'), 'convert_document')
        self.assertTrue(all(isinstance(chunk, TextChunk) for chunk in refused))

    async def test_editor_combines_document_and_image_skills_in_either_order(self):
        self.allow_loud('roles.unknown_tool_in_role')  # This stand omits inference, which supplies finish_task.
        for first, second in (('documents-reading', 'images-basics'), ('images-basics', 'documents-reading')):
            agent = self.agent()
            await self.call_module_async('roles', 'roles_set', agent, 'documents.editor')
            await self._load(agent, first)
            await self._load(agent, second)
            arguments = {'script': '1', 'packages': 'Documents; Pillow'}
            verdict = await self.allowed_async(agent, 'run_python', arguments)
            self.assertTrue(verdict['allowed'], verdict)
            arguments['packages'] = 'Documents; NoSuchPackage'
            self.assertFalse(self.allowed(agent, 'run_python', arguments))

    async def test_editor_can_combine_document_and_image_packages(self):
        for skills in (('documents-reading', 'images-basics'), ('images-basics', 'documents-reading')):
            agent = await self._role('documents.editor')
            for name in skills:
                await self._load(agent, name)
            arguments = {'script': '1', 'context': 'Check declared packages', 'packages': 'Documents ;  Pillow'}
            verdict = await self.allowed_async(agent, 'run_python', arguments)
            self.assertTrue(verdict['allowed'], verdict)
            arguments['packages'] = 'Documents; NoSuchPackage'
            self.assertFalse(self.allowed(agent, 'run_python', arguments))

        await self._load(agent, 'documents-making')
        shell = {'line': 'zbarimg --help', 'commands': 'qrencode, zbarimg', 'context': 'Read help'}
        self.assertTrue(self.allowed(agent, 'run_shell_command', shell))
        shell['commands'] = 'qrencode, ZBARIMG'
        self.assertFalse(self.allowed(agent, 'run_shell_command', shell))

    async def test_reviewer_reads_a_declared_path_with_spaces_and_cannot_write_it(self):
        agent = await self._role('reviewer')
        await self._load(agent, 'documents-reading')
        path = os.path.join(self.workspace, 'Файл с пробелом.txt')
        world.write_bytes(path, b'readable')
        args = (('script', f'open({path!r}).read()'), ('context', 'Read the file'), ('packages', 'Documents'))
        answer = await self._checked(agent, 'run_python', args + (('paths', path + ' r\r\n'),))
        self.assertIn('readable', ''.join(chunk.text for chunk in answer))
        refused = await self._checked(agent, 'run_python', args + (('paths', path + ' rw'),))
        self.assertIn('refused by the pre-launch check', ''.join(chunk.text for chunk in refused))

    async def test_editor_revises_markdown_with_documents_making_alone(self):
        agent = await self._role('documents.editor')
        await self._load(agent, 'documents-making')
        path = os.path.join(self.workspace, 'minutes.md')
        world.write_bytes(path, b'# Meeting\nDraft\n')
        await self._say(agent, 'tool: apply_diff\npath: minutes.md\ndiff: |\n  <<<<<<< SEARCH\n'
                               '  Draft\n  =======\n  Reviewed\n  >>>>>>> REPLACE', 'apply_diff')
        [excerpt] = await self._say(agent, 'tool: read_file_lines\npath: minutes.md\nfrom_line: 2\n'
                                          'to_line: 2\nline_numbers: false', 'read_file_lines')
        self.assertIn('Reviewed', ''.join(chunk.text for chunk in excerpt))
        with open(path, 'rb') as source:
            self.assertEqual(source.read(), b'# Meeting\nReviewed\n')
