# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатные права на общий навык и запуск опубликованных примеров через распознаватель."""
import asyncio
import importlib
import re
import shutil
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.lib.yaml import load
from tests._support import world
from tests._support.waiting import CHILD_DEADLINE
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import A
from tests.stand.archives._support import zip_bytes
from tests.stand.skills._support import COPIES, SkillsStandCase, as_module

SKILL = 'python-scripting'
SCRIPT_TOOLS = {'calculate', 'run_python', 'describe_package', 'run_shell_command'}


def examples(module, skill, heading, filename='SKILL.md'):
    source = Path(ROOT, 'modules', module, '.skills', skill, filename).read_text(encoding='utf-8')
    section = re.split(rf'^{re.escape(heading)}[^\n]*\n', source, maxsplit=1, flags=re.M)[1]
    depth = len(heading.split(' ', 1)[0])
    section = re.split(rf'^#{{1,{depth}}} ', section, maxsplit=1, flags=re.M)[0]
    return [load(block) for block in re.findall(r'~~~yaml\n(.*?)\n~~~', section, re.S)]


class PythonScriptingStand(SkillsStandCase):
    COPIES = COPIES + ('basic_tools', 'typhon_light', 'typhon_heavy', 'safe_shell', 'forwarding',
                       'archives', 'documents', 'graphics3d', 'images', 'video_audio')
    TABLE = {name: {'critical': True} for name in COPIES}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_function', arguments=(A('text'),))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        state = importlib.import_module('modules.typhon_heavy.state')
        self.assertTrue(await self.wait_for(lambda: state.CATALOG is not None))
        await self.wait_skill(SKILL)

    async def role(self, name):
        agent = self.agent()
        await self.call_module_async('roles', 'roles_set', agent, name)
        return agent

    def rights(self, agent):
        headers = tuple(f'tool: {name}\n' for name in SCRIPT_TOOLS | {'load_skill', 'run_python_file'})
        return {record['tool']: record for message in self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages
                if any(key.name == 'type' and value == 'tool' for key, value in message.meta)
                for chunk in message.chunks if hasattr(chunk, 'text') and chunk.text.startswith(headers)
                for record in (self.kernel.kernel_parse_strict_yaml_non_atomic(chunk.text)[0],)}

    async def call_from_feed(self, agent, tool, **arguments):
        with as_module('tester'):
            line = self.kernel.kernel_generate_tool_call_text_atomic(tool, tuple(arguments.items()))
            request = self.acts.kernel_add_message_atomic(agent, Message((TextChunk(line),), author=agent))

        def answer():
            messages = self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages
            current = next(i for i, message in enumerate(messages) if message.id == request)
            if current + 1 < len(messages):
                slot = messages[current + 1]
                if slot.chunks and any(key.name == 'answer' and value for key, value in slot.meta):
                    return slot
            return None

        self.assertTrue(await self.wait_for(answer, CHILD_DEADLINE), (tool, arguments, [
            self.text(message)[:400] for message in self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages[-5:]]))
        return answer()

    async def run_example(self, agent, call, **changes):
        values = dict(call, **changes)
        return await self.call_from_feed(agent, values.pop('tool'), **values)

    @staticmethod
    def text(message):
        chunks = message.chunks_non_atomic() if isinstance(message, Message) else message.chunks
        return '\n'.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))

    def attach(self, agent, stem, ext, data, hint=None):
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension=ext, type_hint=hint, identifier=new_identifier_with_custom_tail(ChunkId, stem))
            message = Message((chunk,), author=agent)
            self.acts.kernel_add_message_atomic(agent, message)
            return message.chunks_non_atomic()[0]

    async def load_skill(self, agent, skill):
        result = await self.call_from_feed(agent, 'load_skill', skill_name=skill)
        self.assertIn(f'Skill {skill} loaded.', self.text(result))
        return result

    async def test_stock_roles_load_without_changing_script_rights(self):
        calculate, save, read = examples('skills', SKILL, '## Workflow')
        rights = importlib.import_module('modules.roles.build.rights')
        roles_state = importlib.import_module('modules.roles.state')
        config = roles_state.SETTINGS.descriptions
        self.addCleanup(setattr, config, 'inference_language', config.inference_language)
        draft = Path(self.tmp_dir('python-scripting-skill-')) / SKILL
        shutil.copytree(self.catalog().find(SKILL).folder, draft)
        checked = await self.tool(self.agent(), 'check_skill', (('path', str(draft)),))
        self.assertIn('No problems found', checked.text)
        for name, language in (('worker', 'en'), ('reviewer', 'ru')):
            with self.subTest(role=name):
                config.inference_language = language
                agent = await self.role(name)
                previous = self.rights(agent)
                grants = [grant for grant in self.grants_of(agent) if grant.tool in SCRIPT_TOOLS]
                self.assertIn(SKILL, previous['load_skill']['description'])
                self.assertTrue(previous['run_python']['description'].startswith('For the rare short, one-off check'))
                self.assertTrue(previous['run_python_file']['description'].startswith('Run a Python script from file.'))
                for lang in ('en', 'ru'):
                    for lod in (0.0, 0.5, 1.0):
                        for tool in SCRIPT_TOOLS.intersection(previous) - {'describe_package', 'run_shell_command'}:
                            rendered = await rights.rerender_async(roles_state.CTX, previous[tool], lang, lod=lod)
                            description = rendered['description']
                            self.assertIn('In long scripts, use `print`', description)
                            self.assertIn('Call methods with `obj.method(...)`', description)
                            self.assertIn('Use `import re` at module level', description)
                            self.assertIn('f(*items, **options)', description)
                            self.assertIn('For the rare short, one-off check' if tool == 'run_python' else 'Calculate an expression',
                                          description)
                            if tool == 'run_python':
                                self.assertIn('output_dir is an alias for feed_attachments_dir', description)
                        offered = await rights.rerender_async(roles_state.CTX, previous['load_skill'], lang, lod=lod)
                        self.assertIn(SKILL, offered['description'])
                        if lod >= 0.5:
                            self.assertIn('Sets up Python tool calls', offered['description'])
                        else:
                            self.assertNotIn('Sets up Python tool calls', offered['description'])
                        if lod == 1.0:
                            self.assertIn('For package APIs, load the matching content skill', offered['description'])
                result = await self.load_skill(agent, SKILL)
                self.assertIn('Python scripting', self.text(result))
                self.assertEqual([grant for grant in self.grants_of(agent) if grant.tool in SCRIPT_TOOLS], grants)
                if 'calculate' in previous:
                    answer = await self.run_example(agent, calculate)
                    self.assertIn('21', self.text(answer))
                await self.load_skill(agent, 'files-read' if name == 'reviewer' else 'files')
                path = save['path'].replace('agent_example', agent.value)
                self.assertEqual(read['path'], save['path'])
                await self.run_example(agent, save, path=path)
                selected = self.attach(agent, 'counts', 'txt', b'7\n8\n')
                answer = await self.run_example(agent, read, path=path, attachments=selected.attachment_reference,
                                                inputs=f'source: {selected.attachment_reference}')
                self.assertIn('rows read 2', self.text(answer))
                self.assertIn('15', self.text(answer))
                if name == 'reviewer':
                    verdict = await self.allowed_async(agent, 'run_python', {'script': '1', 'paths': 'outside.txt w'})
                    self.assertFalse(verdict['allowed'])

        heavy = importlib.import_module('modules.typhon_heavy.state')
        script_files = heavy.SETTINGS.scripts
        self.addCleanup(setattr, script_files, 'files', script_files.files)
        script_files.files = False
        rendered = await rights.rerender_async(roles_state.CTX, previous['run_python'], 'en')
        self.assertIn('output_dir is an alias for feed_attachments_dir', rendered['description'])
        self.assertIn('The script itself has no file functions', rendered['description'])

    async def test_worker_uses_a_delivered_checkpoint_by_current_name(self):
        agent = await self.role('worker')
        await self.load_skill(agent, 'threed-modeling')
        await self.load_skill(agent, 'threed-rendering')
        await self.load_skill(agent, 'threed-looking')
        help_text = await self.call_from_feed(agent, 'describe_package', package='ThreeD', section='bpy_edit')
        self.assertIn('from_pydata', self.text(help_text))
        await self.load_skill(agent, 'files')
        save_build, build = examples('graphics3d', 'threed-modeling', '### Check a small custom mesh')
        preview, = examples('graphics3d', 'threed-rendering', '### Inspect a saved camera and deliver its frame')
        self.attach(agent, 'panel', 'm3d', b'older checkpoint')
        await self.run_example(agent, save_build)
        answer = await self.run_example(agent, build)
        self.assertIn('panel checked 1 Slate', self.text(answer))
        panel, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)
                  and chunk.visible_name.endswith('.m3d')]
        self.assertEqual(panel.visible_name, 'panel (2).m3d')
        self.assertTrue(any(chunk.visible_name == 'panel-preview.png' for chunk in answer.chunks
                            if isinstance(chunk, BinaryChunk)))
        def build_feed_closed():
            return any('panel checked 1 Slate' in self.text(message)
                       and self.acts.kernel_find_activity_atomic(activity) is None
                       for activity, message in self._last.items())

        self.assertTrue(await self.wait_for(build_feed_closed, CHILD_DEADLINE), 'build tool feed was not removed')
        final = await self.run_example(agent, preview, scene=panel.attachment_reference)
        frames = [chunk for chunk in final.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(frames), 1, self.text(final))
        self.assertEqual(frames[0].type_hint, 'image/bgra8')
        found, image = frames[0].meta.find_visible('images.raw')
        self.assertTrue(found)
        self.assertEqual((image['width_px'], image['height_px']), (320, 240))
        self.assertTrue(await frames[0].read_all_async())
        self.assertIn('panel (2).m3d', self.text(final))
        for wrong_script, reason in (
                (save_build['text'].replace('[(0, 1, 2)]', '[(0, 1, 3)]'), 'vertex index out of range'),
                (save_build['text'].replace('append(bpy.data.materials["Slate"])', 'append("Slate")'),
                 'materials.append takes a material')):
            await self.run_example(agent, save_build, text=wrong_script)
            refused = await self.run_example(agent, build)
            self.assertIn(reason, self.text(refused))

    async def test_worker_runs_image_video_and_archive_examples(self):
        agent = await self.role('worker')
        await self.load_skill(agent, 'images-basics')
        await self.load_skill(agent, 'files')
        save_image, image = examples('images', 'images-basics', '## Create a tiny PNG from RGB bytes',
                                     'references/recipes.md')
        await self.run_example(agent, save_image)
        result = await self.run_example(agent, image)
        png, = [chunk for chunk in result.chunks if isinstance(chunk, BinaryChunk)
                and chunk.visible_name == 'rgb-check.png']
        microimg = importlib.import_module('modules.images.lib.microimg')
        pixels = microimg.decode_png(bytes(await png.read_all_async()), want_format='bgr8').frames[0]
        self.assertEqual((pixels.meta.width, pixels.meta.height), (2, 1))
        self.assertEqual(bytes(pixels.data), bytes([0, 0, 255, 0, 255, 0]))

        await self.load_skill(agent, 'video-audio-basics')
        save_frame, disk, feed = examples('video_audio', 'video-audio-basics', '## Read one frame with OpenCV')
        folder = Path(self.workspace, 'media')
        folder.mkdir(exist_ok=True)
        source = Path(ROOT, 'tests/stand/video_audio/golden/video.mp4').read_bytes()
        (folder / 'clip 1.mp4').write_bytes(source)
        self.addCleanup((folder / 'clip 1.mp4').unlink)
        selected = self.attach(agent, 'clip 1', 'mp4', source, 'video/mp4')
        await self.run_example(agent, save_frame)
        calls = ((disk, {}), (feed, {'attachments': selected.attachment_reference,
                                    'inputs': f'input_path: {selected.attachment_reference}\nfrom_feed: true'}))
        for call, overrides in calls:
            answer = await self.run_example(agent, call, **overrides)
            self.assertIn('frame saved', self.text(answer))
            self.assertTrue(any(chunk.visible_name.startswith('frame') for chunk in answer.chunks
                                if isinstance(chunk, BinaryChunk)))
        denied = await self.run_example(agent, disk, paths='media/missing.mp4 r',
                                        inputs=disk['inputs'].replace('clip 1.mp4', 'missing.mp4'))
        self.assertIn('Video could not be opened.', self.text(denied))

        await self.load_skill(agent, 'archives-basics')
        save_script, script, shell = examples('archives', 'archives-basics', '## Scripts and commands')
        folder = Path(self.workspace, 'zip сиквенсы')
        folder.mkdir(exist_ok=True)
        archive = folder / 'Пролёт.zip'
        archive.write_bytes(zip_bytes({'frame.txt': b'one frame'}))
        self.addCleanup(archive.unlink)
        await self.run_example(agent, save_script)
        for call in (script, dict(shell, line=shell['line'].replace('C:/Work', Path(self.workspace).as_posix()))):
            answer = await self.run_example(agent, call)
            self.assertIn('frame.txt', self.text(answer))

    async def test_consultant_has_no_script_rights_or_guide(self):
        agent = await self.role('consultant')
        rights = self.rights(agent)
        self.assertFalse(SCRIPT_TOOLS.intersection(rights))
        self.assertNotIn(SKILL, rights['load_skill']['description'])
        verdict = await self.allowed_async(agent, 'load_skill', {'skill_name': SKILL})
        self.assertFalse(verdict['allowed'])

    async def test_auto_paths_intersects_file_and_executor_rights(self):
        agent = self.agent()
        source = Path(self.workspace, 'folder_probe.py')
        self.addCleanup(source.unlink, missing_ok=True)
        source.write_text('import os\nprint("files", sorted(os.listdir(".")))\n'
                          'with open("attempt.txt", "w") as f:\n    f.write("changed")')
        attempt = Path(self.workspace, 'attempt.txt')
        self.addCleanup(attempt.unlink, missing_ok=True)
        restricted = {'constraint': 'assert: path.each_access\ninner:\n  assert: dict.value_asserts\n'
                                    '  key: mode\n  inner:\n    assert: str.value_in\n    values: ["r"]'}
        # The outer call is read-only while the worker still has read/write on its executor.
        allow = {'constraint': 'assert: const.true'}
        for tool, arguments in [('run_python_file', dict(path=allow, inputs=allow, paths=restricted)),
                                ('run_python', dict(script=allow, inputs=allow, paths=allow)),
                                ('read_file', dict(path=allow, max_len=allow, mode=allow, format=allow))]:
            await self.grant(agent, dict(tool=tool, arguments=arguments))
        self.allow_loud('typhon_heavy.paths_denied')
        result = await self.call_from_feed(agent, 'run_python_file', path=source.name, inputs='paths: example rw')
        answer = self.text(result)
        self.assertIn('folder_probe.py', answer)
        self.assertIn('inputs.paths', answer)
        self.assertFalse(attempt.exists(), answer)
        direct = await self.call_from_feed(agent, 'run_python', script=source.read_text())
        self.assertTrue(attempt.exists(), self.text(direct))
        self.assertEqual(attempt.read_text(), 'changed')

        await self.call_module_async('roles', 'roles_set_tool_grant', agent, 'run_python_file',
                                     dict(arguments=dict(path=allow, inputs=allow, paths={'constraint': 'assert: const.false'})),
                                     'replace')
        result = await self.call_from_feed(agent, 'run_python_file', path=source.name)
        self.assertIn('FileNotFoundError', self.text(result))
        config = importlib.import_module('modules.typhon_heavy.state').SETTINGS.scripts
        self.addCleanup(setattr, config, 'auto_working_dir', config.auto_working_dir)
        config.auto_working_dir = False
        result = await self.call_from_feed(agent, 'run_python', script='import os\nprint(os.listdir("."))')
        self.assertIn('FileNotFoundError', self.text(result))

    async def test_auto_paths_reviewer_and_explicit_scope(self):
        agent = await self.role('reviewer')
        await self.load_skill(agent, 'files-read')
        self.allow_loud('typhon_heavy.paths_denied')
        source = Path(self.workspace, 'folder_probe.py')
        self.addCleanup(source.unlink, missing_ok=True)
        source.write_text('import os\nprint(sorted(os.listdir(".")))\n'
                          'with open("attempt.txt", "w") as f:\n    f.write("changed")')
        for tool, args in [('run_python_file', {'path': source.name}), ('run_python', {'script': source.read_text()})]:
            reply = self.text(await self.call_from_feed(agent, tool, **args))
            self.assertIn(source.name, reply)
            self.assertFalse(Path(self.workspace, 'attempt.txt').exists(), reply)
        for paths in (source.name + ' r', ''):
            reply = self.text(await self.call_from_feed(agent, 'run_python', script='import os\nprint(os.listdir("."))',
                                                       paths=paths))
            self.assertNotIn(source.name, reply)
            self.assertIn('Error', reply)

    async def test_parallel_runs_keep_their_own_directory(self):
        agents = [await self.role('worker'), await self.role('worker')]
        for name in ('cwd_one', 'cwd_two'):
            folder = Path(self.workspace, name)
            folder.mkdir()
            self.addCleanup(shutil.rmtree, folder)
            (folder / 'marker').write_text(name)
        runs = [self.call_from_feed(agent, 'run_python',
                                    script=f'import os\nos.chdir("{name}")\nprint("marker", open("marker").read())')
                for agent, name in zip(agents, ('cwd_one', 'cwd_two'))]
        first, second = await asyncio.gather(*runs)
        self.assertIn('marker cwd_one', self.text(first))
        self.assertIn('marker cwd_two', self.text(second))
        for agent in agents:
            reply = await self.call_from_feed(agent, 'run_python', script='import os\nprint(os.listdir("."))')
            self.assertIn('cwd_one', self.text(reply))
            self.assertIn('cwd_two', self.text(reply))

    async def test_stock_font_read_grants_follow_the_tool_switch(self):
        agent = await self.role('worker')
        source = Path(self.workspace, 'font-check.py')
        source.write_text('print(41 + 1)')
        self.addCleanup(source.unlink, missing_ok=True)
        for module, section, tool, args in (
                ('typhon_heavy', 'scripts', 'run_python', {'script': 'print(41 + 1)'}),
                ('typhon_heavy', 'scripts', 'run_python_file', {'path': source.name}),
                ('safe_shell', 'paths', 'run_shell_command', {'line': 'echo 42'})):
            state = importlib.import_module('modules.' + module + '.state')
            gate = state.FONTS
            if gate is None:
                self.skipTest('no system font folder for this platform')
            config = getattr(state.SETTINGS, section)
            self.addCleanup(setattr, config, 'auto_system_fonts', config.auto_system_fonts)
            config.auto_system_fonts = True
            answer = self.text(await self.call_from_feed(agent, tool, paths=f'temp rw; "{gate.root}" r', **args))
            self.assertIn('42', answer)
            for path in (f'"{gate.root}/subdir" rw', f'"{gate.root}/../outside" r'):
                result = self.text(await self.call_from_feed(agent, tool, paths=path, **args))
                self.assertNotIn('42', result)
            config.auto_system_fonts = False
            answer = self.text(await self.call_from_feed(agent, tool, paths=f'"{gate.root}" r', **args))
            self.assertNotIn('42', answer)
            config.auto_system_fonts = True

    async def test_shell_auto_paths_modes_and_switch(self):
        allow = {'constraint': 'assert: const.true'}
        config = importlib.import_module('modules.safe_shell.state').SETTINGS.paths
        self.addCleanup(setattr, config, 'auto_working_dir', config.auto_working_dir)
        for permitted in ('w', 'r', 'none', 'rw'):
            agent = self.agent()
            path_rule = ('assert: path.each_access\ninner:\n  assert: dict.value_asserts\n'
                         '  key: mode\n  inner:\n    assert: str.value_in\n    values: ["' + permitted + '"]')
            await self.grant(agent, dict(tool='run_shell_command',
                                         arguments=dict(line=allow, paths={'constraint': path_rule})))
            folder = Path(self.workspace, 'shell_' + permitted)
            config.auto_working_dir = permitted != 'rw'
            reply = await self.call_from_feed(agent, 'run_shell_command', line='mkdir ' + folder.name)
            self.assertEqual(folder.exists(), permitted == 'w', self.text(reply))
            if folder.exists():
                self.addCleanup(folder.rmdir)
            reply = await self.call_from_feed(agent, 'run_shell_command', line='ls')
            self.assertEqual('shell_w' in self.text(reply), permitted == 'r', self.text(reply))

    async def test_two_reviewers_edit_and_run_only_their_own_scripts(self):
        first, second = await self.role('reviewer'), await self.role('reviewer')
        paths = []
        diff = '<<<<<<< SEARCH\nprint(41)\n=======\nprint(42)\n>>>>>>> REPLACE'
        for agent in (first, second):
            await self.load_skill(agent, 'files-read')
            path = f'temp/{agent.value}/probe.py'
            paths.append(path)
            reply = await self.call_from_feed(agent, 'write_file', path=path, text='print(41)')
            file = Path(self.workspace, path)
            self.assertTrue(file.is_file(), self.text(reply))
            await self.call_from_feed(agent, 'apply_diff', path=path, diff=diff)
            self.assertEqual(file.read_text().strip(), 'print(42)')
            reply = await self.call_from_feed(agent, 'run_python_file', path=path)
            self.assertIn('42', self.text(reply))

        material = Path(self.workspace, 'material.py')
        material.write_text('print(41)')
        folder = Path(self.workspace, paths[0]).parent
        for wrong in (paths[1], 'material.py', f'temp/{first.value}/nested/script.py',
                      f'temp/{first.value}/text.txt'):
            for tool, field in [('write_file', {'text': 'changed'}), ('apply_diff', {'diff': diff})]:
                verdict = await self.allowed_async(first, tool, dict(path=wrong, **field))
                self.assertFalse(verdict['allowed'], (tool, wrong))
        world.hard_link(material, folder / 'linked.py')
        for tool, field in [('write_file', {'text': 'changed'}), ('apply_diff', {'diff': diff})]:
            await self.call_from_feed(first, tool, path=f'temp/{first.value}/linked.py', **field)
        self.assertEqual(material.read_text(), 'print(41)')

    async def test_reviewer_symbolic_links_resolve_before_write_permission(self):
        reviewer = await self.role('reviewer')
        base = Path(self.workspace)
        personal = base / 'temp' / reviewer.value
        personal.mkdir(parents=True)
        other = base / 'other'
        other.mkdir()
        material = other / 'review.py'
        material.write_text('original')
        script = personal / 'draft.py'
        try:
            script.symlink_to(material)
        except PermissionError:
            self.skipTest('symbolic link creation is unavailable on this host')
        for path in (script, personal / 'review.py'):
            if path != script:
                script.unlink()
                personal.rmdir()
                personal.symlink_to(other, target_is_directory=True)
            verdict = await self.allowed_async(reviewer, 'write_file', dict(path=str(path), text='changed'))
            self.assertFalse(verdict['allowed'])
        self.assertEqual(material.read_text(), 'original')

    async def test_saved_script_without_prior_feed_entries_preserves_caller_references(self):
        worker = await self.role('worker')
        await self.load_skill(worker, 'files')
        with as_module('tester'):
            files = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin', identifier=new_identifier_with_custom_tail(ChunkId, 'sample'))
                for data in (b'one', b'two')]
        refs = [file.attachment_reference for file in files]
        script = Path(self.workspace, 'selected.py')
        self.addCleanup(script.unlink, missing_ok=True)
        script.write_text(
            f'print(list(attachment_filenames) == {refs!r})\n'
            'for filename in attachment_filenames.values():\n'
            '    with open(feed_attachments_dir + "/" + filename, "rb") as f:\n'
            '        print(filename, f.read().decode())', encoding='utf-8')
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, worker, 'run_python_file',
                           (('path', str(script)), ('attachments', tuple(files))))
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text'))
        self.assertIn('True\nsample.bin one\nsample (2).bin two', text)

    async def test_saved_script_combines_packages_and_returns_the_result_file(self):
        worker = await self.role('worker')
        await self.load_skill(worker, 'files')
        for skill in ('images-basics', 'archives-basics', 'video-audio-basics', 'threed-looking', 'documents-reading'):
            await self.load_skill(worker, skill)
        source = """from PIL import Image
import zipfile, cv2, bpy, openpyxl, os
with open(os.path.join(output_dir, "palette.bin"), "rb") as palette:
    color = tuple(palette.read())
image = Image.new("RGB", (2, 1), color)
image.save(os.path.join(output_dir, "saved-result.png"))
print("saved-result", image.size)
"""
        script = Path(self.workspace, 'saved-facades.py')
        script.write_text(source, encoding='utf-8')
        self.addCleanup(script.unlink, missing_ok=True)
        self.attach(worker, 'palette', 'bin', bytes((200, 30, 80)))
        answer = await self.call_from_feed(worker, 'run_python_file', path=script.name,
                                           packages='Pillow; Archives; OpenCV; ThreeD; Documents',
                                           attachments='palette.bin')
        self.assertIn('saved-result (2, 1)', self.text(answer))
        png, = [c for c in answer.chunks if isinstance(c, BinaryChunk) and c.visible_name == 'saved-result.png']
        microimg = importlib.import_module('modules.images.lib.microimg')
        pixels = microimg.decode_png(bytes(await png.read_all_async()), want_format='bgr8').frames[0]
        self.assertEqual(bytes(pixels.data), bytes((80, 30, 200)) * 2)

    async def test_worker_moves_files_and_extracts_zip_parts_through_stock_grants(self):
        worker = await self.role('worker')
        staged = Path(self.workspace) / 'Sequence staging'
        staged.mkdir()
        self.addCleanup(shutil.rmtree, staged, True)
        zip_bytes_by_part = [zip_bytes({f'04-shatter-camera/{n:04}.png': bytes([n]) for n in range(start, start + 2)})
                             for start in (0, 2)]
        source = staged / 'Sequence part 1 (.zip)'
        source.write_bytes(zip_bytes_by_part[0])
        renamed = staged / 'Sequence part 1.zip'
        def relative(path):
            return path.relative_to(self.workspace).as_posix()

        move = {'source': relative(source), 'destination': relative(renamed)}
        self.assertFalse((await self.allowed_async(worker, 'move_file', move))['allowed'])
        reviewer = await self.role('reviewer')
        await self.load_skill(reviewer, 'files-read')
        self.assertFalse((await self.allowed_async(reviewer, 'move_file', move))['allowed'])
        await self.load_skill(worker, 'files')
        await self.call_from_feed(worker, 'move_file', **move)
        self.assertFalse(source.exists())
        self.assertEqual(renamed.read_bytes(), zip_bytes_by_part[0])

        occupied = staged / 'occupied.zip'
        occupied.write_bytes(b'existing')
        result = await self.call_from_feed(worker, 'move_file', source=relative(renamed), destination=relative(occupied))
        self.assertIn('taken', self.text(result).casefold())
        self.assertEqual(occupied.read_bytes(), b'existing')
        self.assertTrue(renamed.exists())
        outside = Path(self.tmp_dir('outside-move-right-')) / 'outside.zip'
        outside.write_bytes(b'outside')
        for arg in ('source', 'destination'):
            denied = dict(move, source=relative(renamed), destination=relative(staged / 'new.zip'))
            denied[arg] = outside.as_posix()
            text = self.text(await self.call_from_feed(worker, 'move_file', **denied))
            self.assertIn(f'argument «{arg}» failed', text)
        self.assertEqual(outside.read_bytes(), b'outside')

        await self.load_skill(worker, 'archives-basics')
        second = staged / 'Sequence part 2 (.zip)'
        second.write_bytes(zip_bytes_by_part[1])
        frames = staged / 'Frames'
        for archive in (renamed, second):
            result = await self.call_from_feed(worker, 'read_binary_file', path=relative(archive))
            name = next(chunk.visible_name for chunk in result.chunks if isinstance(chunk, BinaryChunk))
            request = {'archive_path': name, 'dest': relative(frames), 'strip_prefix': '04-shatter-camera/'}
            text = self.text(await self.call_from_feed(worker, 'archive_extract', **request))
            self.assertIn('2 files', text)
        self.assertEqual([path.name for path in sorted(frames.iterdir())], [f'{n:04}.png' for n in range(4)])
        self.assertEqual([path.read_bytes() for path in sorted(frames.iterdir())], [bytes([n]) for n in range(4)])
        request['dest'] = relative(staged / 'Wrong prefix')
        wrong = self.text(await self.call_from_feed(worker, 'archive_extract', **dict(request, strip_prefix='other')))
        self.assertIn('0002.png', wrong)
        self.assertFalse((staged / 'Wrong prefix').exists())
        request.update(dest=relative(frames), overwrite='false')
        skipped = self.text(await self.call_from_feed(worker, 'archive_extract', **request))
        self.assertIn('not overwritten', skipped)
        self.assertIn('04-shatter-camera/0003.png', skipped)

        collision = staged / 'conflict.zip'
        collision.write_bytes(zip_bytes({'04-shatter-camera/conflict.png': b'1',
                                         '04-shatter-camera/./conflict.png': b'2'}))
        result = await self.call_from_feed(worker, 'read_binary_file', path=relative(collision))
        name = next(chunk.visible_name for chunk in result.chunks if isinstance(chunk, BinaryChunk))
        dest = staged / 'Conflict output'
        result = await self.call_from_feed(worker, 'archive_extract', archive_path=name, dest=relative(dest),
                                           strip_prefix='04-shatter-camera/')
        self.assertIn('conflict at', self.text(result))
        self.assertFalse(dest.exists())

        delivery = staged / 'Delivery' / 'Frames'
        await self.call_from_feed(worker, 'move_file', source=relative(frames), destination=relative(delivery))
        self.assertFalse(frames.exists())
        self.assertEqual((delivery / '0003.png').read_bytes(), b'\x03')

    async def test_reviewer_reads_cell_style_and_link(self):
        worker = await self.role('worker')
        await self.load_skill(worker, 'documents-making')
        folder = Path(self.workspace, 'tables')
        folder.mkdir(exist_ok=True)
        source = folder / 'status 1.xlsx'
        self.addCleanup(source.unlink, missing_ok=True)
        script = '''from openpyxl import Workbook
from openpyxl.styles import PatternFill
book = Workbook()
cell = book.active["A1"]
cell.value = "ready"
cell.fill = PatternFill(patternType="solid", fgColor="FF286050")
cell.hyperlink = "https://example.com/"
book.save("tables/status 1.xlsx")
'''
        answer = await self.call_from_feed(worker, 'run_python', packages='Documents', paths='tables/status 1.xlsx w',
                                           script=script)
        self.assertTrue(source.is_file(), self.text(answer))
        reviewer = await self.role('reviewer')
        await self.load_skill(reviewer, 'documents-reading')
        help_text = await self.call_from_feed(reviewer, 'describe_package', package='Documents', section='xlsx_more')
        self.assertIn('fgColor', self.text(help_text))
        script = Path(self.workspace, 'review-sheet.py')
        script.write_text('from openpyxl import load_workbook\n'
                          'cell = load_workbook(source).active["A1"]\n'
                          '[cell.value, cell.fill.fgColor.rgb, getattr(cell, "hyperlink", None)]', encoding='utf-8')
        self.addCleanup(script.unlink, missing_ok=True)
        answer = await self.call_from_feed(reviewer, 'run_python_file', path=script.name,
                                           packages='Documents', paths='tables/status 1.xlsx r',
                                           inputs='source: tables/status 1.xlsx')
        for sample in ('ready', 'FF286050', 'https://example.com/'):
            self.assertIn(sample, self.text(answer))
