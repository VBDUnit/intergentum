# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатные права на общий навык и запуск опубликованных примеров через распознаватель."""
import asyncio
import importlib
import io
import re
import shutil
import zipfile
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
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
                data, extension=ext, type_hint=hint, id_tail=stem)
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
                self.assertTrue(self.allowed(agent, 'load_skill', {'skill_name': SKILL}))
                self.assertNotIn('No skills are available', previous['load_skill']['description'])
                for lang in ('en', 'ru'):
                    for lod in (0.0, 0.5, 1.0):
                        for tool in ('calculate', 'run_python', 'run_python_file', 'run_shell_command'):
                            if tool not in previous:
                                continue
                            rendered = await rights.rerender_async(roles_state.CTX, previous[tool], lang, lod=lod)
                            root = rendered['description']
                            self.assertLessEqual(len(root), 500)
                            if tool != 'calculate':
                                self.assertIn('report.xlsx w', rendered['arguments']['paths']['description'])
                            if tool == 'run_shell_command':
                                continue
                            self.assertIn('exit(value)', root)
                            self.assertNotIn('file=', root)
                            self.assertNotIn('attachments[0]', root)
                            self.assertEqual('publish_result(obj)' in root, tool != 'calculate')
                        offered = await rights.rerender_async(roles_state.CTX, previous['load_skill'], lang, lod=lod)
                        if name == 'worker':
                            self.assertIn(SKILL, offered['arguments']['skill_name']['description'])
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
                answer = await self.run_example(agent, read, path=path, attachments=selected.attachment_reference)
                self.assertIn('rows read 2', self.text(answer))
                self.assertIn('15', self.text(answer))
                if name == 'reviewer':
                    for tool, args in [('run_python', dict(script='1')), ('run_python_file', dict(path=path))]:
                        for separator in (' ', ':', '\t', '\n'):
                            for mode in ('r', 'w', 'rw'):
                                declaration = 'outside.txt' + separator + mode
                                verdict = await self.allowed_async(agent, tool, dict(args, paths=declaration))
                                self.assertIs(verdict['allowed'], mode == 'r', (tool, declaration, verdict))

        heavy = importlib.import_module('modules.typhon_heavy.state')
        script_files = heavy.SETTINGS.scripts
        self.addCleanup(setattr, script_files, 'files', script_files.files)
        script_files.files = False
        for path, phrase in (('Files/Attachments', 'feed_attachments_dir is read-only'),
                             ('Files/File operations', 'No open() or os here')):
            answer = await self.call_from_feed(agent, 'describe_tool', name='run_python', section=path)
            self.assertIn(phrase, self.text(answer))

    async def test_artist_uses_a_delivered_checkpoint_by_current_name(self):
        agent = await self.role('graphics3d.artist')
        await self.load_skill(agent, 'threed-modeling')
        await self.load_skill(agent, 'threed-rendering')
        await self.load_skill(agent, 'threed-looking')
        help_text = await self.call_from_feed(agent, 'describe_package', package='ThreeD', section='bpy_edit')
        self.assertIn('from_pydata', self.text(help_text))
        await self.load_skill(agent, 'files')
        # A fixed fixture exercises the saved camera example even when the modelling guide changes.
        script = """import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
mesh = bpy.data.meshes.new("Panel mesh")
mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (0, 1, 0)], [], [(0, 1, 2)])
panel = bpy.data.objects.new("Panel", mesh)
bpy.context.collection.objects.link(panel)
panel.data.materials.append(bpy.data.materials.new("Slate"))
publish_result(f"panel checked {len(panel.data.polygons)} {panel.data.materials[0].name}")
bpy.ops.object.camera_add(location=(0, 0, 4))
bpy.context.object.name = "Panel camera"
bpy.context.scene.camera = bpy.context.object
m3d.save("temp/panel.m3d")
m3d.render(renderer="projection", size=(160, 120), path="temp/panel-preview.png")
publish_result(file="temp/panel.m3d")
publish_result(file="temp/panel-preview.png")
"""
        save_build = dict(tool='write_file', path='temp/panel.py', text=script)
        build = dict(tool='run_python_file', path='temp/panel.py', packages='ThreeD',
                     paths='temp/panel.m3d rw\ntemp/panel-preview.png rw')
        preview, = examples('graphics3d', 'threed-rendering', '### Inspect a saved camera and deliver its frame')
        old = self.attach(agent, 'panel', 'm3d', b'older checkpoint')
        await self.run_example(agent, save_build)
        answer = await self.run_example(agent, build)
        self.assertIn('panel checked 1 Slate', self.text(answer))
        panel, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)
                  and chunk.visible_name.endswith('.m3d')]
        self.assertEqual(panel.visible_name, 'panel.m3d')
        self.assertEqual(old.visible_name, panel.visible_name)
        self.assertNotEqual(old.attachment_reference, panel.attachment_reference)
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
        self.assertIn(panel.visible_name, self.text(final))
        for wrong_script, reason in (
                (save_build['text'].replace('[(0, 1, 2)]', '[(0, 1, 3)]'), 'vertex index out of range'),
                (save_build['text'].replace('append(bpy.data.materials.new("Slate"))', 'append("Slate")'),
                 'materials.append takes a material')):
            await self.run_example(agent, save_build, text=wrong_script)
            refused = await self.run_example(agent, build)
            self.assertIn(reason, self.text(refused))

    async def test_camera_guides_publish_the_diagnosis_to_the_artist(self):
        agent = await self.role('graphics3d.artist')
        for skill in ('threed-modeling', 'threed-looking', 'threed-diagnostics', 'files'):
            await self.load_skill(agent, skill)
        source = """import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.object.camera_add(location=(0, 0, 4))
bpy.context.object.name = "AtlasCameraA"
bpy.context.object.data.lens = 47
bpy.context.scene.camera = bpy.context.object
publish_result(bpy.context.scene)
"""
        scene = await self.call_from_feed(agent, 'run_python', packages='ThreeD', script=source)
        model, = [c for c in scene.chunks if isinstance(c, BinaryChunk)]
        for skill in ('threed-looking', 'threed-diagnostics'):
            guide = Path(ROOT, 'modules', 'graphics3d', '.skills', skill, 'SKILL.md').read_text(encoding='utf-8')
            script = guide.split('**Short script.**', 1)[1].split('```python\n', 1)[1].split('\n```', 1)[0]
            filename = f'temp/{skill}.py'
            await self.call_from_feed(agent, 'write_file', path=filename, text=script)
            answer = await self.call_from_feed(agent, 'run_python_file', path=filename, packages='ThreeD',
                                               attachments=model.attachment_reference)
            self.assertIn('AtlasCameraA 47', self.text(answer), skill)
            if skill == 'threed-diagnostics':
                self.assertRegex(self.text(answer), r'(?m)^[1-9]\d* [1-9]\d*$')

    async def test_artist_can_reopen_both_runner_chapters_and_the_package(self):
        agent = await self.role('images.artist')
        await self.load_skill(agent, 'images-basics')
        for name in ('run_python', 'run_python_file'):
            root = self.text(await self.call_from_feed(agent, 'describe_tool', name=name))
            self.assertIn('publish_result(obj)', root)
            self.assertNotIn('publish_result(file=', root)
            self.assertIn('# Files', root)
            for path, phrase in (('FI_les/Atta-chments', 'attachments[0]["text"]'),
                                 ('Files/missing', '## Attachments'),
                                 ('Publishing/Existing files', 'publish_result(file=path)')):
                text = self.text(await self.call_from_feed(agent, 'describe_tool', name=name, section=path))
                self.assertIn(phrase, text, (name, path))
        package = await self.call_from_feed(agent, 'describe_package', package='Pillow')
        self.assertIn('Image', self.text(package))

    async def test_documents_package_lists_reach_both_runners(self):
        agent = await self.role('documents.editor')
        await self.load_skill(agent, 'documents-making')
        source = 'import openpyxl, matplotlib.pyplot, qrcode\npublish_result("ready, A; B")'
        path = Path(self.workspace, 'separators.py')
        path.write_text(source, encoding='utf-8')
        self.addCleanup(path.unlink, missing_ok=True)
        for packages in ('Documents;Matplotlib;Codes', 'Documents,Matplotlib,Codes',
                         'Documents, Matplotlib; Codes', ' ; documents, ,Matplotlib;CODES,Documents;'):
            for runner, args in (('run_python', dict(script=source)), ('run_python_file', dict(path=path.name))):
                with self.subTest(runner=runner, packages=packages):
                    reply = await self.call_from_feed(agent, runner, packages=packages, **args)
                    self.assertIn('ready, A; B', self.text(reply))
        # Forbidden names must prevent the whole call, even if the body uses only the permitted ones.
        source = 'publish_result("not" + " executed")'
        path.write_text(source, encoding='utf-8')
        for value in ('Unknown,Documents;Codes', 'Documents;ThreeD,Codes', 'Documents,Codes;Unknown'):
            for runner, args in (('run_python', dict(script=source)), ('run_python_file', dict(path=path.name))):
                reply = await self.call_from_feed(agent, runner, packages=value, **args)
                self.assertIn('«packages»', self.text(reply))
                self.assertNotIn('not executed', self.text(reply))

    async def test_command_lists_reach_shell_with_composed_rights(self):
        agent = await self.role('documents.editor')
        for skill in ('documents-making', 'images-basics'):
            await self.load_skill(agent, skill)
        line = 'convert -version && identify -version; compare -version'
        for commands in ('convert,identify,compare', 'convert;identify;compare',
                         'convert; identify, compare', ' ,convert;identify;; compare, convert '):
            with self.subTest(commands=commands):
                reply = self.text(await self.call_from_feed(agent, 'run_shell_command', line=line, commands=commands))
                self.assertEqual(reply.count('Version: ImageMagick'), 3, reply)
                self.assertIn('[exit code: 0]', reply)
        for value in ('soffice,copy', 'cp', 'cp;identify,compare', 'convert,copy;identify', 'convert;identify,curl',
                      'Convert,identify;compare', 'convert;soffice'):
            self.assertFalse(self.allowed(agent, 'run_shell_command', dict(line=line, commands=value)), value)
        denied = await self.call_from_feed(agent, 'run_shell_command', line='convert -version', commands='convert;cp')
        self.assertIn('«commands»', self.text(denied))
        self.assertNotIn('Version: ImageMagick', self.text(denied))
        reply = await self.call_from_feed(agent, 'run_shell_command', line='compare -version', commands='convert;identify')
        self.assertNotIn('Version: ImageMagick', self.text(reply))

    async def test_mixed_packages_in_both_load_orders_and_after_retraction(self):
        for first, second in (('documents-making', 'images-basics'), ('images-basics', 'documents-making')):
            agent = await self.role('documents.editor')
            await self.load_skill(agent, first)
            first_rights = self.rights(agent)
            await self.load_skill(agent, second)
            for runner in ('run_python', 'run_python_file'):
                def accepts(names):
                    constraint = self.rights(agent)[runner]['arguments']['packages']['constraint']
                    tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(constraint, 'yaml', strict=True)
                    return tree.check(names) is True

                self.assertTrue(accepts('Pillow,Documents;Codes'), (first, runner))
                source = first_rights[runner]['arguments']['packages']['constraint']
                removed, = self.kernel.kernel_parse_strict_yaml_non_atomic(source)
                result = self.call_module('roles', 'roles_retract_tool_argument_limit', agent, runner, 'packages', removed)
                self.assertNotEqual(result.status, 'refused', result.reason)
                self.assertFalse(accepts('Pillow,Documents;Codes'))
                self.assertEqual(accepts('Pillow'), second == 'images-basics')
                self.assertEqual(accepts('Documents;Codes'), second == 'documents-making')

    async def test_legacy_conditions_stay_separate_and_ambiguous_names_are_refused(self):
        agent = await self.role('documents.editor')
        await self.load_skill(agent, 'documents-making')
        runner = 'run_python'

        def listing(names, separators):
            return {'assert': 'str.split_each', 'separators': separators,
                    'inner': {'assert': 'str.norm.trimmed', 'inner': {
                        'assert': 'str.value_in', 'values': names, 'case_sensitive': False}}}

        def accepts(value):
            return self.allowed(agent, runner, {'script': '1', 'packages': value})

        async def extend(condition):
            await self.call_module_async('roles', 'roles_extend_tool_argument_limit',
                                         agent, runner, 'packages', condition, None)

        old = listing(['Pillow', 'Archives'], [';'])
        await extend(old)
        self.assertTrue(accepts('Pillow;Archives'))
        for value in ('Pillow,Archives', 'Pillow;Documents', 'Documents,Archives'):
            self.assertFalse(accepts(value), value)
        new = listing(['Pillow', 'Archives'], [';', ','])
        await extend(new)
        self.assertTrue(accepts('Pillow,Archives;Documents'))
        self.call_module('roles', 'roles_retract_tool_argument_limit', agent, runner, 'packages', new)
        self.assertTrue(accepts('Pillow;Archives'))
        self.assertFalse(accepts('Pillow,Archives'))
        for tool, field, legacy, item in (('run_python', 'packages', ';', 'Pillow,Documents'),
                                          ('run_python_file', 'packages', ';', 'Pillow,Documents'),
                                          ('run_shell_command', 'commands', ',', 'convert;curl')):
            bad = listing([item], [legacy])
            reason = self.call_module('roles', 'roles_check_extend_tool_argument_limit', agent, tool, field, bad)
            self.assertIn('reserved', reason)
            rule = self.kernel.kernel_dump_strict_yaml_non_atomic(bad)
            right = dict(tool=tool, arguments={field: {'constraint': rule}})
            issues = self.call_module('roles', 'roles_check_rights', [right])
            self.assertTrue(any('reserved' in message for message in issues), issues)
            with self.assertRaisesRegex(ValueError, 'reserved'):
                await self.grant(agent, right)
        with self.assertRaisesRegex(ValueError, 'reserved'):
            await extend(listing(['Pillow,Documents'], [';']))
        self.assertFalse(accepts('Pillow,Documents'))

    async def test_artist_runs_image_example(self):
        agent = await self.role('images.artist')
        await self.load_skill(agent, 'images-basics')
        await self.load_skill(agent, 'files')
        save_image, image = examples('images', 'images-basics', '## Create a tiny PNG from RGB bytes',
                                     'references/recipes.md')
        await self.run_example(agent, save_image)
        result = await self.run_example(agent, image)
        png, = [chunk for chunk in result.chunks if isinstance(chunk, BinaryChunk)
                and chunk.visible_name.endswith('.png')]
        microimg = importlib.import_module('modules.images.lib.microimg')
        pixels = microimg.decode_png(bytes(await png.read_all_async()), want_format='bgr8').frames[0]
        self.assertEqual((pixels.meta.width, pixels.meta.height), (2, 1))
        self.assertEqual(bytes(pixels.data), bytes([0, 0, 255, 0, 255, 0]))

    async def test_scope_recipes_use_selected_input_and_file_only_access(self):
        agent = await self.role('images.artist')
        for skill in ('images-basics', 'images-color-diagnostics', 'files'):
            await self.load_skill(agent, skill)
        guide = world.read_text(Path(self.catalog().find('images-color-diagnostics').folder, 'SKILL.md'))
        line = guide.split('```sh\n', 1)[1].split('\n```', 1)[0].replace('<workdir>', Path(self.workspace).as_posix())
        script = guide.split('```python\n', 1)[1].split('\n```', 1)[0]
        created = await self.call_from_feed(
            agent, 'run_python', packages='Pillow',
            script='from PIL import Image\npublish_result(Image.new("RGB", (120, 120), (32, 64, 128)))')
        image, = [c for c in created.chunks if isinstance(c, BinaryChunk)]
        await self.call_from_feed(agent, 'write_file', path='draft.png', content=image.attachment_reference,
                                  mode='attachment')
        checked = await self.call_from_feed(agent, 'run_shell_command', line=line, commands='image-scopes, publish_result',
                                            paths='draft.png r; draft-scopes.png rw')
        self.assertIn('[exit code: 0]', self.text(checked))
        plot, = [c for c in checked.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(plot.visible_name, 'draft-scopes.png')
        self.assertEqual(await plot.read_all_async(), world.read_bytes(Path(self.workspace, 'draft-scopes.png')))
        world.write_text(Path(self.workspace, 'measure.py'), script)
        report = await self.call_from_feed(agent, 'run_python_file', path='measure.py', packages='Pillow',
                                           attachments=image.attachment_reference)
        plots = [c for c in report.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(len(plots), 1, self.text(report))
        self.assertEqual(await plots[0].read_all_async(), await plot.read_all_async())
        self.assertIn('32', self.text(report))

    async def test_artist_receives_pillow_snapshots_from_both_runners(self):
        agent = await self.role('images.artist')
        await self.load_skill(agent, 'files')
        await self.load_skill(agent, 'images-animation')
        source = Path(self.workspace, 'temp', 'animation.py')
        source.parent.mkdir(exist_ok=True)
        self.addCleanup(source.unlink, missing_ok=True)
        script = """from PIL import Image, ImageSequence, ImageDraw
a = Image.new("RGB", (2, 2), "red")
b = Image.new("RGB", (2, 2), "blue")
im = ImageSequence.build([a, b], duration=100, loop=3)
im.seek(1)
ImageDraw.Draw(im).rectangle((0, 0, 1, 1), fill="green")
print(im)
publish_result(im, im.copy(), end="")
im.paste(b, (0,0))
publish_result(im, end="")
assert im.tell() == 1
im.close()
"""
        source.write_text(script, encoding='utf-8')
        local, sent = [], []

        def observe(event):
            for message in self.acts.kernel_get_feed_snapshot_non_atomic(event.activity_id).messages:
                meta = {key.name: value for key, value in message.meta}
                if meta.get('no_forward'):
                    local.extend(c for c in message.chunks if isinstance(c, BinaryChunk))
                if meta.get('forward_group') == 'Script results':
                    sent.extend(c.id for c in message.chunks if isinstance(c, BinaryChunk))

        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', observe, module='observe-images')
        mi = importlib.import_module('modules.images.lib.microimg')
        for tool, kwargs in [('run_python', dict(script=script)), ('run_python_file', dict(path='temp/animation.py'))]:
            with self.subTest(tool=tool):
                local.clear()
                sent.clear()
                result = await self.call_from_feed(agent, tool, packages='Pillow', **kwargs)
                files = [c for c in result.chunks if isinstance(c, BinaryChunk)]
                self.assertEqual(len(files), 3, self.text(result))
                self.assertEqual([c.id for c in files], sent)
                self.assertEqual(len(local), 1)
                self.assertEqual(len({c.id for c in local + files}), 4)
                self.assertEqual([(c.type_hint, c.extension) for c in local + files],
                                 [('image/' + fmt, 'png') for fmt in ('apng', 'apng', 'png', 'apng')])
                red, green, blue = (bytes(bgr) * 4 for bgr in [(0, 0, 255), (0, 128, 0), (255, 0, 0)])
                for item, pixels in zip(local + files, [[red, green], [red, green], [green], [red, blue]]):
                    anim = mi.decode(bytes(await item.read_all_async()), want_format='bgr8')
                    self.assertEqual([f.data for f in anim.frames], pixels)
                    if len(pixels) > 1:
                        self.assertEqual(anim.meta.loop_count, 3)
                        self.assertEqual([f.duration_ms for f in anim.frames], [100, 100])
                reply = await self.call_from_feed(agent, 'run_python', packages='Pillow', attachments=tuple(files),
                                                  script="""from PIL import Image, ImageSequence
items = [Image.open(a["path"]) for a in attachments]
assert [im.n_frames for im in items] == [2, 1, 2]
assert [im.total_duration for im in items] == [200, 0, 200]
assert [ImageSequence.Iterator(im)[im.n_frames-1].getpixel((0,0))[:3] for im in items] == [(0,128,0), (0,128,0), (0,0,255)]
publish_result("reopened")
""")
                self.assertIn('reopened', self.text(reply))

    async def test_media_editor_runs_video_example(self):
        agent = await self.role('video_audio.editor')
        await self.load_skill(agent, 'files')
        await self.load_skill(agent, 'video-audio-basics')
        save_frame, disk, feed = examples('video_audio', 'video-audio-basics', '## Read one frame with OpenCV')
        folder = Path(self.workspace, 'media')
        folder.mkdir(exist_ok=True)
        source = Path(ROOT, 'tests/stand/video_audio/golden/video.mp4').read_bytes()
        (folder / 'clip 1.mp4').write_bytes(source)
        self.addCleanup((folder / 'clip 1.mp4').unlink)
        selected = self.attach(agent, 'clip 1', 'mp4', source, 'video/mp4')
        await self.run_example(agent, save_frame)
        calls = ((disk, {}), (feed, {'attachments': selected.attachment_reference}))
        for call, overrides in calls:
            answer = await self.run_example(agent, call, **overrides)
            frames = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
            self.assertEqual(len(frames), 1, self.text(answer))
            self.assertTrue(frames[0].visible_name.endswith('.png'))
            data = bytes(await frames[0].read_all_async())
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
            if call is disk:
                reference = data
            else:
                self.assertEqual(data, reference)
        await self.load_skill(agent, 'images-color-diagnostics')
        frame = next(chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk))
        measured = await self.call_from_feed(agent, 'image_color_diagnostics', image=frame.attachment_reference,
                                             rect='2x2+0+0', sampling='full')
        self.assertIn('%', self.text(measured))
        denied = await self.run_example(agent, disk, paths='media/missing.mp4 r',
                                        inputs=disk['inputs'].replace('clip 1.mp4', 'missing.mp4'))
        self.assertIn('Video could not be opened.', self.text(denied))

    async def test_worker_keeps_utility_rights_in_both_load_orders(self):
        names = ('files', 'archives-basics', 'archives-safety', 'naming', 'python-scripting')
        for order in (names, names[::-1]):
            worker = await self.role('worker')
            for name in order:
                await self.load_skill(worker, name)
            for name in ('documents-making', 'images-basics', 'threed-modeling', 'video-audio-basics'):
                self.assertFalse(self.allowed(worker, 'load_skill', {'skill_name': name}), name)
                self.assertNotIn(name, self.rights(worker)['load_skill']['description'])
            for package in ('Documents', 'Pillow', 'ThreeD', 'OpenCV', 'Archives;Documents'):
                self.assertFalse(self.allowed(worker, 'describe_package', {'package': package}), package)
                self.assertFalse(self.allowed(worker, 'run_python', {'script': 'print(1)', 'packages': package}))
            self.assertTrue(self.allowed(worker, 'describe_package', {'package': 'Archives'}))
            for name in ('zip', 'convert', 'blender', 'qrencode', 'ffmpeg'):
                self.assertEqual(self.allowed(worker, 'run_shell_command', {'commands': name, 'line': name}),
                                 name == 'zip', name)
            for tool in ('create_document', 'scene_new', 'image_create_canvas', 'run_python_full'):
                self.assertNotIn(tool, {g.tool for g in self.grants_of(worker)})

    async def test_worker_can_package_a_model_but_cannot_edit_the_scene(self):
        worker = await self.role('worker')
        source = Path(ROOT, 'modules/graphics3d/.workspace_seed/3d/teapot_studio.m3d').read_bytes()
        model = self.attach(worker, 'sample', 'm3d', source, 'model/x-m3d')
        await self.load_skill(worker, 'archives-basics')
        result = await self.call_from_feed(worker, 'archive_create', files=model.attachment_reference,
                                           names='example.m3d', format='zip')
        copies = [chunk for chunk in result.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(copies), 1, self.text(result))
        result = await self.call_from_feed(worker, 'archive_extract', archive_path=copies[0].attachment_reference,
                                           dest='model-output')
        extracted = Path(self.workspace, 'model-output', 'example.m3d')
        self.assertTrue(extracted.is_file(), self.text(result))
        self.assertEqual(extracted.read_bytes(), source)
        self.assertFalse(self.allowed(worker, 'load_skill', {'skill_name': 'threed-modeling'}))
        self.assertNotIn('create_object', {g.tool for g in self.grants_of(worker)})

    async def test_worker_runs_archive_example(self):
        agent = await self.role('worker')
        await self.load_skill(agent, 'files')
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

    async def test_consultant_reads_the_guide_without_an_executor_grant(self):
        agent = await self.role('consultant')
        self.assertIn(SKILL, self.rights(agent)['load_skill']['description'])
        self.assertFalse(SCRIPT_TOOLS.intersection(self.rights(agent)))
        await self.load_skill(agent, SKILL)
        self.assertFalse(SCRIPT_TOOLS.intersection(self.rights(agent)))
        guide = str(Path(self.catalog().find(SKILL).folder, 'SKILL.md'))
        read = await self.call_from_feed(agent, 'read_file', path=guide)
        self.assertIn('# Python scripting', self.text(read))
        # The consultant's existing scope depends on path and include. Its extension is refused independently.
        self.allow_loud('skills.grant_refused')
        result = await self.load_skill(agent, 'documents-reading')
        self.assertIn('Right on search_files was not granted', self.text(result))
        self.assertIn('uses', self.text(result))
        help_text = await self.call_from_feed(agent, 'describe_package', package='Documents', section='xlsx_more')
        self.assertIn('openpyxl', self.text(help_text))
        self.assertNotIn('create_document', {grant.tool for grant in self.grants_of(agent)})

    async def test_editor_can_look_up_its_actual_tools(self):
        agent = await self.role('documents.editor')
        await self.load_skill(agent, 'documents-making')
        for name in ('create_document', 'render_page'):
            result = await self.call_from_feed(agent, 'describe_tool', name=name)
            self.assertTrue(self.text(result).startswith(name + '\n'), self.text(result)[:180])
        lookup, = examples('documents', 'documents-making', '### Excel rows')[:1]
        answer = await self.run_example(agent, lookup)
        self.assertIn('Sheet1!clear-row:5', self.text(answer))
        denied = await self.call_from_feed(agent, 'describe_tool', name='run_python_full')
        absent = await self.call_from_feed(agent, 'describe_tool', name='missing_runner')
        # The catalogue has interchangeable endings for the same refusal.
        for reply, name in ((denied, 'run_python_full'), (absent, 'missing_runner')):
            self.assertIn(f'There is no tool {name}.', self.text(reply))
            self.assertNotIn('publish_result', self.text(reply))

    async def test_coordinator_packages_selected_files_only(self):
        # The compact fixture has no static_graph. The full team stand exercises both edge tools.
        self.allow_loud('roles.unknown_tool_in_role')
        agent = await self.role('orchestrator')
        warnings = self.notifications(self.kernel, code='roles.unknown_tool_in_role')
        self.assertCountEqual([n.payload['tool'] for n in warnings], ['graph_add_edge', 'graph_remove_edge'])
        offered = self.rights(agent)['load_skill']['description']
        self.assertIn('archives-packaging', offered)
        self.assertNotIn('- archives-basics:', offered)
        before = {grant.tool for grant in self.grants_of(agent)}
        self.assertFalse(self.allowed(agent, 'load_skill', {'skill_name': 'archives-basics'}))
        await self.load_skill(agent, 'archives-packaging')
        after = {grant.tool for grant in self.grants_of(agent)}
        self.assertEqual(after - before, {'archive_create', 'archive_list', 'archive_test', 'read_file'} - before)
        self.assertFalse(before - after)
        page = self.attach(agent, 'page', 'md', b'[notes](texts/notes.md)')
        old = self.attach(agent, 'notes', 'md', b'old')
        new = self.attach(agent, 'notes', 'md', b'approved')
        self.assertEqual(old.visible_name, new.visible_name)
        self.assertNotEqual(old.attachment_reference, new.attachment_reference)
        create = dict(files=(page, new), names='index.md\ntexts/notes.md', format='zip')
        self.assertTrue(self.allowed(agent, 'archive_create', create))
        for change in (dict(dest='out.zip'), dict(paths='notes.md'), dict(overwrite='true'), dict(format='tar'),
                       dict(files=(page,) * 17), dict(files=(TextChunk('plain'),)), dict(names='../index.md'),
                       dict(names='/absolute.md'), dict(names='a' * 257)):
            self.assertFalse(self.allowed(agent, 'archive_create', dict(create, **change)), change.keys())
        self.assertTrue(self.allowed(agent, 'archive_create', {'files': (new,) * 16}))
        args = dict(create, files=page.attachment_reference + ', ' + new.attachment_reference)
        for names, phrase in [('one', '1 names for 2 files'), ('a.md\na.md', 'same name')]:
            reply = await self.call_from_feed(agent, 'archive_create', **dict(args, names=names))
            self.assertIn(phrase, self.text(reply))
            self.assertFalse(any(isinstance(c, BinaryChunk) for c in reply.chunks))
        result = await self.call_from_feed(agent, 'archive_create', **args)
        archive, = [c for c in result.chunks if isinstance(c, BinaryChunk)]
        with zipfile.ZipFile(io.BytesIO(await archive.read_all_async())) as z:
            self.assertEqual(z.namelist(), ['index.md', 'texts/notes.md'])
            self.assertEqual(z.read('index.md'), b'[notes](texts/notes.md)')
            self.assertEqual(z.read('texts/notes.md'), b'approved')
        for tool, phrase in [('archive_list', 'texts/notes.md'), ('archive_test', '2 files checked, all intact')]:
            checked = await self.call_from_feed(agent, tool, archive_path=archive.attachment_reference)
            self.assertIn(phrase, self.text(checked))
            self.assertFalse(self.allowed(agent, tool, dict(archive_path=(archive,), password='test')))
            self.assertFalse(self.allowed(agent, tool, dict(archive_path=(page,))))
        self.assertFalse(self.allowed(agent, 'archive_list', dict(archive_path=(archive,), recursive='yes')))
        self.assertNotIn('archive_extract', after)
        self.assertFalse(self.allowed(agent, 'archive_extract', dict(archive_path=(archive,), dest='test')))

    async def test_packing_preserves_broader_existing_rights_in_both_orders(self):
        names = ('archives-packaging', 'archives-basics', 'archives-safety', 'files')
        for sequence in (names, tuple(reversed(names))):
            worker = await self.role('worker')
            self.assertFalse(self.allowed(worker, 'load_skill', {'skill_name': 'archives-packaging'}))
            for skill in sequence:
                if skill == 'archives-packaging':
                    # Simulate a separate assignment by the operator. Keep worker's own allowlist intact.
                    taught = await self.tool(worker, 'load_skill', (('skill_name', skill),))
                    self.assertIn('Skill archives-packaging loaded.', taught.text)
                    self.assertNotIn('not granted', taught.text)
                else:
                    await self.load_skill(worker, skill)
            item = self.attach(worker, 'table', 'csv', b'a,b')
            result = await self.call_from_feed(worker, 'archive_create', files=item.attachment_reference,
                                               names='table.csv', format='tar')
            archive, = [c for c in result.chunks if isinstance(c, BinaryChunk)]
            self.assertTrue(archive.visible_name.endswith('.tar'))
            checked = await self.call_from_feed(worker, 'archive_list', archive_path=archive.attachment_reference)
            self.assertIn('table.csv', self.text(checked))
            self.assertTrue(self.allowed(worker, 'describe_package', {'package': 'Archives'}))
            self.assertFalse(self.allowed(worker, 'describe_package', {'package': 'Documents'}))

    async def test_worker_paths_are_checked_and_explained_once_by_the_executor(self):
        worker = await self.role('worker')
        await self.load_skill(worker, 'files')
        root = Path(self.workspace)
        source, target, saved = (root / name for name in ('input file.txt', 'result.txt', 'copy.py'))
        for path in (source, target, saved):
            self.addCleanup(path.unlink, missing_ok=True)
        source.write_bytes(b'payload')
        script = ('with open("input file.txt") as f:\n    data = f.read()\n'
                  'with open("result.txt", "w") as f:\n    f.write(data)\n'
                  'publish_result(file="input file.txt")\nexit(data)')
        saved.write_text(script, encoding='utf8')
        line = f'echo -n payload > "{target.as_posix()}"; publish_result --file "{source.as_posix()}"'
        cases = [('run_python', dict(script=script)), ('run_python_file', dict(path=saved.name)),
                 ('run_shell_command', dict(line=line, commands='publish_result'))]
        for tool, args in cases:
            for paths, notes in [('input file.txt r\nresult.txt w', 0), ('input file.txt:r\nresult.txt\tw', 1)]:
                with self.subTest(tool=tool, paths=paths):
                    before = self.acts.kernel_get_feed_snapshot_non_atomic(worker).messages
                    verdict = await self.allowed_async(worker, tool, dict(args, paths=paths))
                    self.assertIs(verdict['allowed'], True, verdict)
                    self.assertEqual(len(self.acts.kernel_get_feed_snapshot_non_atomic(worker).messages), len(before))
                    answer = await self.call_from_feed(worker, tool, paths=paths, **args)
                    text = self.text(answer)
                    self.assertEqual(text.count('In paths, interpreted'), notes, text)
                    self.assertTrue(target.is_file(), text)
                    self.assertEqual(target.read_bytes(), b'payload')
                    target.unlink()
                    files = [c for c in answer.chunks if isinstance(c, BinaryChunk)]
                    self.assertEqual(len(files), 1, text)
                    self.assertEqual(bytes(await files[0].read_all_async()), b'payload')
                    if tool == 'run_shell_command':
                        self.assertIn('[exit code: 0]', text)
                    else:
                        self.assertEqual([c.text for c in answer.chunks
                                          if c.meta.try_get(AREA_GLOBAL, 'script_output') == (True, 'value')],
                                         ['payload'], text)
            for bad in ('input file.txt:r\nresult.txt:w\nbad', 'input file.txt:r\nresult.txt:w\nresult.txt:r',
                        'input file.txt:r\nresult.txt:w\n../outside:r', 'input file.txt:r\nresult.txt w\nr'):
                with self.subTest(tool=tool, paths=bad):
                    answer = await self.call_from_feed(worker, tool, paths=bad, **args)
                    text = self.text(answer)
                    self.assertIn('paths', text)
                    self.assertNotIn('In paths, interpreted', text)
                    self.assertFalse(target.exists(), text)
                    self.assertFalse(any(isinstance(c, BinaryChunk) for c in answer.chunks))

        script = 'publish_result(file="input file.txt")\n1 / 0'
        saved.write_text(script, encoding='utf8')
        for tool, args in [('run_python', dict(script=script)), ('run_python_file', dict(path=saved.name))]:
            answer = await self.call_from_feed(worker, tool, paths='input file.txt\nr', **args)
            text = self.text(answer)
            self.assertIn('division by zero', text)
            self.assertEqual(text.count('In paths, interpreted'), 1, text)
            self.assertIn(r"'input file.txt\nr' as 'input file.txt r'", text)
            self.assertEqual(sum(isinstance(c, BinaryChunk) for c in answer.chunks), 1, text)

    async def test_auto_paths_intersects_file_and_executor_rights(self):
        agent = self.agent()
        source = Path(self.workspace, 'folder_probe.py')
        self.addCleanup(source.unlink, missing_ok=True)
        source.write_text('import os\npublish_result("files", sorted(os.listdir(".")))\n'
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
        result = await self.call_from_feed(agent, 'run_python', script='import os\nos.listdir(".")')
        self.assertIn('FileNotFoundError', self.text(result))

    async def test_auto_paths_reviewer_and_explicit_scope(self):
        agent = await self.role('reviewer')
        await self.load_skill(agent, 'files-read')
        self.allow_loud('typhon_heavy.paths_denied')
        source = Path(self.workspace, 'folder_probe.py')
        self.addCleanup(source.unlink, missing_ok=True)
        source.write_text('import os\npublish_result(sorted(os.listdir(".")))\n'
                          'with open("attempt.txt", "w") as f:\n    f.write("changed")')
        for tool, args in [('run_python_file', {'path': source.name}), ('run_python', {'script': source.read_text()})]:
            reply = self.text(await self.call_from_feed(agent, tool, **args))
            self.assertIn(source.name, reply)
            self.assertFalse(Path(self.workspace, 'attempt.txt').exists(), reply)
        for paths in (source.name + ' r', ''):
            reply = self.text(await self.call_from_feed(agent, 'run_python', script='import os\nos.listdir(".")',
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
                                    script=f'import os\nos.chdir("{name}")\n"marker " + open("marker").read()')
                for agent, name in zip(agents, ('cwd_one', 'cwd_two'))]
        first, second = await asyncio.gather(*runs)
        self.assertIn('marker cwd_one', self.text(first))
        self.assertIn('marker cwd_two', self.text(second))
        for agent in agents:
            reply = await self.call_from_feed(agent, 'run_python', script='import os\nos.listdir(".")')
            self.assertIn('cwd_one', self.text(reply))
            self.assertIn('cwd_two', self.text(reply))

    async def test_stock_font_read_grants_follow_the_tool_switch(self):
        agent = await self.role('worker')
        source = Path(self.workspace, 'font-check.py')
        source.write_text('"font-check-ok"')
        self.addCleanup(source.unlink, missing_ok=True)
        for module, section, tool, args in (
                ('typhon_heavy', 'scripts', 'run_python', {'script': '"font-check-ok"'}),
                ('typhon_heavy', 'scripts', 'run_python_file', {'path': source.name}),
                ('safe_shell', 'paths', 'run_shell_command', {
                    'commands': 'publish_result', 'line': 'publish_result --text font-check-ok'})):
            state = importlib.import_module('modules.' + module + '.state')
            gate = state.FONTS
            if gate is None:
                self.skipTest('no system font folder for this platform')
            config = getattr(state.SETTINGS, section)
            self.addCleanup(setattr, config, 'auto_system_fonts', config.auto_system_fonts)
            config.auto_system_fonts = True
            answer = self.text(await self.call_from_feed(agent, tool, paths=f'temp rw; "{gate.root}" r', **args))
            self.assertIn('font-check-ok', answer)
            for path in (f'"{gate.root}/subdir" rw', f'"{gate.root}/../outside" r'):
                result = self.text(await self.call_from_feed(agent, tool, paths=path, **args))
                self.assertIn('argument «paths» failed', result)
                self.assertNotIn('font-check-ok', result)
            config.auto_system_fonts = False
            answer = self.text(await self.call_from_feed(agent, tool, paths=f'"{gate.root}" r', **args))
            self.assertIn('argument «paths» failed', answer)
            self.assertNotIn('font-check-ok', answer)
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
        diff = '<<<<<<< SEARCH\npublish_result(41)\n=======\npublish_result(42)\n>>>>>>> REPLACE'
        for agent in (first, second):
            await self.load_skill(agent, 'files-read')
            path = f'temp/{agent.value}/probe.py'
            paths.append(path)
            reply = await self.call_from_feed(agent, 'write_file', path=path, text='publish_result(41)')
            file = Path(self.workspace, path)
            self.assertTrue(file.is_file(), self.text(reply))
            await self.call_from_feed(agent, 'apply_diff', path=path, diff=diff)
            self.assertEqual(file.read_text().strip(), 'publish_result(42)')
            reply = await self.call_from_feed(agent, 'run_python_file', path=path)
            self.assertIn('42', self.text(reply))

        material = Path(self.workspace, 'material.py')
        material.write_text('publish_result(41)')
        folder = Path(self.workspace, paths[0]).parent
        for wrong in (paths[1], 'material.py', f'temp/{first.value}/nested/script.py',
                      f'temp/{first.value}/text.txt'):
            for tool, field in [('write_file', {'text': 'changed'}), ('apply_diff', {'diff': diff})]:
                verdict = await self.allowed_async(first, tool, dict(path=wrong, **field))
                self.assertFalse(verdict['allowed'], (tool, wrong))
        world.hard_link(material, folder / 'linked.py')
        for tool, field in [('write_file', {'text': 'changed'}), ('apply_diff', {'diff': diff})]:
            await self.call_from_feed(first, tool, path=f'temp/{first.value}/linked.py', **field)
        self.assertEqual(material.read_text(), 'publish_result(41)')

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

    async def test_selected_shell_input_with_each_material_grant(self):
        grants = {
            'worker': (None, 'archives-basics'),
            'documents.editor': ('documents-making', 'documents-reading'),
            'graphics3d.artist': ('threed-cad', 'threed-camera', 'threed-detailing', 'threed-diagnostics',
                                  'threed-lighting', 'threed-looking', 'threed-materials', 'threed-modeling',
                                  'threed-rendering'),
            'images.artist': ('images-animation', 'images-basics', 'images-vector'),
            'video_audio.editor': ('video-audio-basics',),
        }
        source = (b'<svg xmlns="http://www.w3.org/2000/svg" width="12" height="8">'
                  b'<rect width="12" height="8" fill="red"/></svg>')
        for role, skills in grants.items():
            for skill in skills:
                with self.subTest(role=role, skill=skill):
                    agent = await self.role(role)
                    if skill:
                        await self.load_skill(agent, skill)
                    item = self.attach(agent, 'original', 'svg', source, 'image/svg+xml')
                    controls = dict(line='publish_result --input 1', commands='publish_result')
                    if skill == 'images-vector':
                        controls = dict(line='echo --input 1 | rsvg-convert | publish_result --name result.png',
                                        commands='rsvg-convert,publish_result')
                    answer = await self.call_from_feed(agent, 'run_shell_command',
                                                       attachments=item.attachment_reference, **controls)
                    files = [c for c in answer.chunks if isinstance(c, BinaryChunk)]
                    self.assertEqual(len(files), 1, self.text(answer))
                    self.assertNotEqual(files[0].id, item.id)
                    data = bytes(await files[0].read_all_async())
                    if skill == 'images-vector':
                        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
                        self.assertEqual((int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')),
                                         (12, 8))
                    else:
                        self.assertEqual(data, source)

    async def test_shell_publications_with_composed_rights_in_both_orders(self):
        for order in (('files', 'archives-basics'), ('archives-basics', 'files')):
            worker = await self.role('worker')
            item = self.attach(worker, 'sample', 'bin', b'\x00ok')
            for name in order:
                await self.load_skill(worker, name)
            send = dict(commands='publish_result', attachments=item.attachment_reference)
            result = await self.call_from_feed(
                worker, 'run_shell_command', line='echo PRIVATE; publish_result --input 1; '
                'echo --input 1 | publish_result --name copy.dat; publish_result --text DONE', **send)
            message = self.text(result)
            self.assertIn('DONE', message)
            self.assertNotIn('PRIVATE', message)
            files = [c for c in result.chunks if isinstance(c, BinaryChunk)]
            self.assertEqual(len(files), 2, message)
            self.assertEqual(len({item.id, *(c.id for c in files)}), 3)
            self.assertEqual([bytes(c.try_read(0, c.size)) for c in files], [b'\x00ok'] * 2)
            for denied in ('curl', 'patch,curl', 'publish_result,curl'):
                self.assertFalse(self.allowed(worker, 'run_shell_command', {'commands': denied, 'line': 'curl'}))

    async def test_shell_cancellation_between_windows_keeps_only_the_confirmed_result(self):
        from unittest.mock import patch
        output = importlib.import_module('modules.safe_shell.output')
        worker = await self.role('worker')
        sample = Path(self.workspace, 'big.bin')
        sample.write_bytes(b'X' * (2 << 20))
        self.addCleanup(sample.unlink, missing_ok=True)
        midway, release = asyncio.Event(), asyncio.Event()
        owners = []
        original = output.Output._handle

        async def hold(receiver, system, request):
            result = await original(receiver, system, request)
            if request['kind'] == 'next' and not owners:
                owners.append(receiver.activity.id)
                midway.set()
                await release.wait()
            return result

        with patch.object(output.Output, '_handle', hold):
            run = asyncio.create_task(self.call_from_feed(
                worker, 'run_shell_command', commands='publish_result', paths='big.bin r',
                line=f'echo PRIVATE; publish_result --text FINISHED; publish_result --file "{sample.as_posix()}"'))
            try:
                self.assertTrue(await self.wait_for(lambda: midway.is_set() or run.done(), 18))
                if owners:
                    with as_module('tester'):
                        await self.acts.kernel_delete_activity_async(owners[0])
            finally:
                release.set()
            answer = await run
        self.assertTrue(owners, self.text(answer))
        self.assertNotIn('PRIVATE', self.text(answer))
        self.assertEqual(self.text(answer).count('FINISHED'), 1, self.text(answer))
        self.assertFalse(any(isinstance(c, BinaryChunk) for c in answer.chunks))
        again = await self.call_from_feed(worker, 'run_shell_command', commands='publish_result',
                                          line='publish_result --text NEXT')
        self.assertIn('NEXT', self.text(again))

    async def test_named_files_survive_both_runners_and_forwarding(self):
        agent = await self.role('worker')
        await self.load_skill(agent, 'files')
        root = Path(self.workspace)
        samples = [('Report.csv', b'report'), ('Отчёт за год.v2.csv', b'year'), ('empty.csv', b''),
                   ('left/Report.csv', b'left'), ('right/Report.csv', b'right'), ('README', b'no suffix'),
                   ('.hidden', b'dotfile'), ('bad__tail.csv', b'never sent')]
        for name, data in samples:
            path = root / name
            if not path.parent.exists():
                path.parent.mkdir()
                self.addCleanup(path.parent.rmdir)
            path.write_bytes(data)
            self.addCleanup(path.unlink, missing_ok=True)
        source = root / 'named.py'
        self.addCleanup(source.unlink, missing_ok=True)
        for tool in ('run_python', 'run_python_file'):
            async def run(script):
                source.write_text(script, encoding='utf8')
                args = {'path': source.name} if tool == 'run_python_file' else {'script': script}
                answer = await self.call_from_feed(agent, tool, **args)
                self.assertFalse(self.acts.kernel_activity_exists_atomic(answer.author))
                files = [c for c in answer.chunks if isinstance(c, BinaryChunk)]
                self.assertEqual(len({c.id for c in files}), len(files))
                return [(c.custom_tail, c.extension, c.visible_name, bytes(await c.read_async(0, c.size)))
                        for c in files], self.text(answer)

            with self.subTest(tool=tool):
                first = 'publish_result(file="Report.csv")'
                expected = ('Report', 'csv', 'Report.csv', b'report')
                files, text = await run(first)
                self.assertEqual(files, [expected], text)
                lines = [first, first, 'publish_result("Report.csv")']
                lines.extend(f'publish_result(file={name!r})' for name, _ in samples[1:])
                files, text = await run('\n'.join(lines))
                self.assertEqual(files, [expected, expected,
                                         ('Отчёт за год.v2', 'csv', 'Отчёт за год.v2.csv', b'year'),
                                         ('empty', 'csv', 'empty.csv', b''),
                                         ('Report', 'csv', 'Report.csv', b'left'),
                                         ('Report', 'csv', 'Report.csv', b'right'),
                                         ('README', 'bin', 'README.bin', b'no suffix'),
                                         ('.hidden', 'bin', '.hidden.bin', b'dotfile')], text)
                self.assertIn('Report.csv', text)
                self.assertIn('file name', text)

    async def test_real_publications_survive_both_runners_and_stopping(self):
        agent = await self.role('worker')
        await self.load_skill(agent, 'files')
        source = Path(self.workspace, 'twice.py')
        self.addCleanup(source.unlink, missing_ok=True)
        item = self.attach(agent, 'original', 'bin', b'bytes', 'application/octet-stream')
        state = {}

        def sent(event):
            if event.message.meta.try_get(AREA_GLOBAL, 'forward_group') != (True, 'Script results'):
                return
            state['inner'] = event.activity_id
            state['ids'].extend(c.id for c in event.message.chunks_non_atomic())

        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', sent, module='observe-output')
        for wrapper in (False, True):
            for outcome, end in (('normal', 'exit("RESULT")'), ('error', '1 / 0'),
                                 ('stop', 'while True:\n    pass')):
                with self.subTest(wrapper=wrapper, outcome=outcome):
                    state.clear()
                    state['ids'] = []
                    script = ('print("LOCAL ONLY")\npublish_result(attachment=0)\n'
                              'publish_result(attachment=0)\n' + end)
                    args = {'attachments': item.attachment_reference}
                    if wrapper:
                        source.write_text(script, encoding='utf8')
                        args['path'] = source.name
                    else:
                        args['script'] = script
                    tool = 'run_python_file' if wrapper else 'run_python'
                    run = asyncio.create_task(self.call_from_feed(agent, tool, **args))
                    if outcome == 'stop':
                        self.assertTrue(await self.wait_for(lambda: len(state['ids']) == 2 or run.done(), 12))
                        if not run.done():
                            with as_module('tester'):
                                await self.acts.kernel_delete_activity_async(state['inner'])
                    result = await run
                    message = self.text(result)
                    self.assertNotIn('LOCAL ONLY', message)
                    if outcome == 'error':
                        self.assertIn('division by zero', message)
                    files = [c for c in result.chunks if isinstance(c, BinaryChunk)]
                    self.assertEqual(len(files), 2, message)
                    self.assertEqual([c.id for c in files], state['ids'])
                    self.assertEqual(len({item.id, *state['ids']}), 3)
                    self.assertEqual([c.body_token for c in files], [item.body_token] * 2)
                    self.assertEqual([c.text for c in result.chunks
                                      if c.meta.try_get(AREA_GLOBAL, 'script_output') == (True, 'value')],
                                     ['RESULT'] if outcome == 'normal' else [])

    async def test_saved_script_without_prior_feed_entries_preserves_caller_references(self):
        worker = await self.role('worker')
        await self.load_skill(worker, 'files')
        with as_module('tester'):
            files = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin', id_tail='sample')
                for data in (b'one', b'two')]
            copy = self.acts.kernel_copy_chunk_atomic(files[0])
            note = TextChunk('read me\n', id_tail='note')
        selected = (*files, files[0], note, copy, note)
        refs = [file.attachment_reference for file in (*files, copy)]
        script = Path(self.workspace, 'selected.py')
        self.addCleanup(script.unlink, missing_ok=True)
        script.write_text(
            f'assert [item["id"] for item in attachments] == {[item.attachment_reference for item in selected]!r}\n'
            f'assert list(attachment_filenames) == {refs!r}\n'
            'for item in attachments:\n'
            '    if "text" in item:\n'
            '        publish_result(item["text"].rstrip("\\n"), end="")\n'
            '    else:\n'
            '        with open(item["path"], "rb") as f:\n'
            '            publish_result(attachment_filenames[item["id"]], f.read().decode(), end="")', encoding='utf-8')
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, worker, 'run_python_file',
                           (('path', str(script)), ('attachments', selected)))
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text'))
        self.assertIn('sample.bin one\nsample (2).bin two\nsample.bin one\nread me\nsample (3).bin one\nread me', text)

    async def test_published_files_round_trip_through_five_real_facades(self):
        worker = self.agent()
        skills = ('files', 'images-basics', 'archives-basics', 'video-audio-basics', 'threed-looking', 'documents-reading')
        await self.grant(worker, {'tool': 'load_skill', 'arguments': {'skill_name': {
            'constraint': 'assert: str.value_in\nvalues: [' + ', '.join(skills) + ']'}}})
        for skill in skills:
            await self.load_skill(worker, skill)
        scratch = Path(self.workspace, 'facades')
        world.makedirs(scratch)
        self.addCleanup(world.remove_tree, scratch, True)
        source = """from PIL import Image
from pydub import AudioSegment
import bpy, openpyxl, zipfile
d = "facades/"
book = openpyxl.Workbook()
book.active["A1"] = 125
book.save(d + "book.xlsx")
Image.new("RGB", (4, 3), (3, 5, 7)).save(d + "pic.png")
AudioSegment.silent(duration=100, frame_rate=8000).export(d + "sound.wav", format="wav")
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
bpy.context.object.name = "Solid"
m3d.save(d + "scene.m3d")
z = zipfile.ZipFile(d + "data.zip", "w")
z.writestr("a.txt", "hello")
z.close()
for name in ["book.xlsx", "pic.png", "sound.wav", "scene.m3d", "data.zip"]:
    publish_result(file=d + name)
"""
        packages = 'Pillow; Archives; Pydub; ThreeD; Documents'
        answer = await self.call_from_feed(worker, 'run_python', script=source, packages=packages,
                                           paths='facades rw')
        items = [c for c in answer.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual([x.extension for x in items], ['xlsx', 'png', 'wav', 'm3d', 'zip'], self.text(answer))
        verify = """from PIL import Image
from pydub import AudioSegment
import bpy, openpyxl, zipfile
paths = [a["path"] for a in attachments]
assert openpyxl.load_workbook(paths[0]).active["A1"].value == 125
assert Image.open(paths[1]).getpixel((0, 0))[:3] == (3, 5, 7)
assert len(AudioSegment.from_wav(paths[2])) == 100
m3d.load(paths[3], replace=True)
assert len(bpy.data.objects["Solid"].data.vertices) == 8
assert zipfile.ZipFile(paths[4]).read("a.txt") == b"hello"
publish_result("five checked")
"""
        answer = await self.call_from_feed(worker, 'run_python', script=verify, packages=packages,
                                           attachments=tuple(items))
        self.assertIn('five checked', self.text(answer))

    async def test_saved_script_combines_packages_and_returns_the_result_file(self):
        # This checks package composition independently of any one production role.
        worker = self.agent()
        skills = ('files', 'images-basics', 'archives-basics', 'video-audio-basics', 'threed-looking', 'documents-reading')
        await self.grant(worker, {'tool': 'load_skill', 'arguments': {'skill_name': {
            'constraint': 'assert: str.value_in\nvalues: [' + ', '.join(skills) + ']'}}})
        for skill in skills:
            await self.load_skill(worker, skill)
        source = """from PIL import Image
import zipfile, cv2, bpy, openpyxl
assert attachments[0]["id"] == palette_id
with open(attachments[0]["path"], "rb") as palette:
    color = tuple(palette.read())
image = Image.new("RGB", (2, 1), color)
image.save("saved-result.png")
publish_result(file="saved-result.png")
publish_result("saved-result " + str(image.size))
"""
        script = Path(self.workspace, 'saved-facades.py')
        script.write_text(source, encoding='utf-8')
        self.addCleanup(script.unlink, missing_ok=True)
        self.addCleanup(Path(self.workspace, 'saved-result.png').unlink, missing_ok=True)
        palette = self.attach(worker, 'palette', 'bin', bytes((200, 30, 80)))
        answer = await self.call_from_feed(worker, 'run_python_file', path=script.name,
                                           packages='Pillow; Archives; OpenCV; ThreeD; Documents',
                                           attachments=palette.attachment_reference,
                                           paths='saved-result.png rw',
                                           inputs='palette_id: ' + palette.attachment_reference)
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
            name = next(chunk.attachment_reference for chunk in result.chunks if isinstance(chunk, BinaryChunk))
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
        name = next(chunk.attachment_reference for chunk in result.chunks if isinstance(chunk, BinaryChunk))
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
        worker = await self.role('documents.editor')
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
                          '[cell.value, cell.fill.fgColor.rgb, cell.hyperlink.target]', encoding='utf-8')
        self.addCleanup(script.unlink, missing_ok=True)
        answer = await self.call_from_feed(reviewer, 'run_python_file', path=script.name,
                                           packages='Documents', paths='tables/status 1.xlsx r',
                                           inputs='source: tables/status 1.xlsx')
        for sample in ('ready', 'FF286050', 'https://example.com/'):
            self.assertIn(sample, self.text(answer))
