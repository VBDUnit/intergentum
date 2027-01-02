# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Розыгрыш трассы rose через распознаватель, штатные права и обе двери архивов."""
import importlib
import re
import shutil
from pathlib import Path
from textwrap import indent

from kernel.activities import added_messages
from kernel.entities.activity import ToolLaunchParams
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.archives._support import zip_bytes
from tests.stand.recognizer._support import RecognizerStandCase, as_module

MODULES = ('archives', 'basic_tools', 'files', 'recognizer', 'safe_shell', 'typhon_heavy')
HEAVY = 'run_python'
SHELL = 'run_shell_command'


class ArchivePathsTest(RecognizerStandCase):
    def load_modules(self):
        self.workspace = Path(self.tmp_dir('archive-work-')).resolve()
        modules = Path(self.tmp_dir('archive-modules-'))
        for name in MODULES:
            shutil.copytree(Path(ROOT) / 'modules' / name, modules / name,
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = modules / 'files' / 'settings.toml'
        settings.write_text(settings.read_text(encoding='utf8').replace('override = ""',
                            f'override = "{self.workspace.as_posix()}"', 1), encoding='utf8')
        load_modules(self.kernel, str(modules), {name: {'critical': True} for name in MODULES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        lib = importlib.import_module('modules.typhon_heavy.lib.typhon_heavy')
        self.addAsyncCleanup(lib.aclose)
        state = importlib.import_module('modules.typhon_heavy.state')
        self.assertTrue(await self.wait_for(lambda: state.CATALOG is not None))
        self.worker = self.agent()
        skill = (Path(ROOT) / 'modules/archives/.skills/archives-basics/SKILL.md').read_text(encoding='utf8')
        grants = skill.split('```tool-grants\n', 1)[1].split('\n```', 1)[0]
        for name in (HEAVY, SHELL):
            block = re.search(rf'(?m)^  - tool: {name}\n((?: {{4,}}[^\n]*\n?)+)', grants)[1]
            self.right(self.worker, name, extra='\n'.join(line[4:] for line in block.splitlines()) + '\n')
        self.completed = []
        self.explained = []

        def capture(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if getattr(activity, 'tool_name', None) in (HEAVY, SHELL):
                messages = self.acts.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages
                local = ''.join(self.text_of(m) for m in messages[:-1] if self.meta_of(m).get('no_forward'))
                self.completed.append(local + self.text_of(messages[-1]))

        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', capture, module='grab-paths')

        def explain(payload):
            for _, message in added_messages(payload):
                if message.meta.find_visible('forward_group')[0]:
                    self.explained.extend(chunk.text for chunk in message.chunks_non_atomic()
                                          if hasattr(chunk, 'text'))

        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', explain, module='explain-paths')

    def submit(self, name, **arguments):
        text = self.kernel.kernel_generate_tool_call_text_atomic(name, tuple(arguments.items()))
        self.say(self.worker, text)

    async def execute(self, name, **arguments):
        previous = len(self.completed)
        self.submit(name, **arguments)
        self.assertTrue(await self.wait_for(lambda: len(self.completed) > previous), self.feed(self.worker))
        return self.completed[-1]

    def with_path_right(self, allowed):
        self.worker = self.agent()
        paths = '  paths:\n    constraint: |\n'
        tree = '      assert: path.access_within\n      allowed: |-\n' + indent(allowed, '        ') + '\n'
        for name in (HEAVY, SHELL):
            extra = self.always_true(name)
            self.assertIn(paths + '      assert: const.true\n', extra)
            self.right(self.worker, name, extra=extra.replace(paths + '      assert: const.true\n', paths + tree))

    async def test_nested_declaration_must_fit_the_effective_right(self):
        cases = (
            ('project r\nproject/temp rw', (
                ('project rw\nproject/temp rw', False),
                ('project r', True),
                ('project/temp r', True),
                ('project:r\nproject/temp:rw', True),
                ('project/temp\nrw', True),
                ('project\trw', False),
                ('project:r\nprojective:w', False),
                ('project:r\nproject:w', False),
                ('project r\nproject/temp r', True),
                ('project r\nproject/temp rw', True),
                ('projective r', False),
                ('project/* r', False),
                ('', True),
                (None, True),
            )),
            ('project:rw', (('project r', False),)),
            ('project rw\nproject/temp r', (
                ('project rw', False),
                ('project rw\nproject/temp r', True),
                ('project/temp w', False),
                ('list:\n"project/temp\u2003" rw', False),
            )),
            ('shots r, final r', (
                ('shots r, final r', False),
                ('shots r', False),
                ('final r', False),
                ('"shots r, final" r', True),
            )),
            ('project rw', (
                ('project rw\nproject/tmp rw', True),
                ('project rw\nproject/temp r\nproject/temp/deep rw', True),
            )),
            ('list:\nproject rw; project/temp deny, project/temp/deep rw', (
                ('project rw', False),
                ('project/temp r', False),
                ('project/temp/deep rw', True),
            )),
        )
        marker = 0
        for allowed, requests in cases:
            self.with_path_right(allowed)
            for paths, permitted in requests:
                for name in (HEAVY, SHELL):
                    marker += 1
                    with self.subTest(allowed=allowed, paths=paths, tool=name):
                        token = f'body-ran-{marker:03}'
                        source = ({'script': f'print("{token}")'} if name == HEAVY
                                  else {'line': f'echo {token}', 'commands': 'echo'})
                        args = {} if paths is None else {'paths': paths}
                        explanation_start = len(self.explained)
                        result = await self.execute(name, context='Run only if the declared tree fits', **source, **args)
                        self.assertEqual(token in result, permitted, result)
                        if not permitted:
                            self.assertIn('paths', '\n'.join(self.explained[explanation_start:]))

    async def test_captured_working_directory_is_used_by_the_right_and_both_bodies(self):
        original = self.workspace / 'point'
        later = self.workspace / 'new-work'
        (later / 'point').mkdir(parents=True)
        original.mkdir()
        for folder, value in ((original, 'original base'), (later / 'point', 'later base')):
            (folder / 'marker.txt').write_text(value, encoding='utf8')

        def switch(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if activity.tool_name in (HEAVY, SHELL):
                self.kernel.globals.kernel_global_set_atomic('working_dir', later.as_posix())

        self.subscribe(self.kernel, 'after_kernel_create_tool_activity_atomic', switch,
                       module='move-working-directory', priority=-100)
        self.with_path_right(f'{original.as_posix()} r')
        for name, code in (
            (HEAVY, {'script': 'print(open("point/marker.txt").read())'}),
            (SHELL, {'commands': 'cat', 'line': f'cat "{original.as_posix()}/marker.txt"'}),
        ):
            with as_module('tester'):
                self.kernel.globals.kernel_global_set_atomic('working_dir', self.workspace.as_posix())
            result = await self.execute(name, paths='point r', context='Read from the captured working directory', **code)
            self.assertIn('original base', result)
            self.assertNotIn('later base', result)

    async def test_background_child_uses_its_own_captured_base(self):
        original = self.workspace / 'point'
        original.mkdir()
        (original / 'marker.txt').write_text('background original base', encoding='utf8')
        later = self.workspace / 'later'
        later.mkdir()
        self.with_path_right(f'{original.as_posix()} r')
        self.right(self.worker, 'run_in_background')

        def switch(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if activity.tool_name == HEAVY:
                self.kernel.globals.kernel_global_set_atomic('working_dir', later.as_posix())

        self.subscribe(self.kernel, 'after_kernel_create_tool_activity_atomic', switch,
                       module='move-background-directory', priority=-100)
        payload = ToolLaunchParams(HEAVY, (('script', 'print(open("point/marker.txt").read())'), ('paths', 'point r')))
        call = self.kernel.kernel_generate_tool_call_text_atomic('run_in_background', (), payload=payload)
        self.say(self.worker, call)
        self.assertTrue(await self.wait_for(lambda: self.completed), self.feed(self.worker))
        self.assertIn('background original base', self.completed[-1])

    async def test_redundant_rule_does_not_block_moving_a_directory(self):
        self.with_path_right('project rw')
        root = self.workspace / 'project'
        for name in ('python', 'shell'):
            (root / name / 'child').mkdir(parents=True)
            (root / name / 'child/marker.txt').write_text(name, encoding='utf8')
        relative = 'project rw\nproject/python/child rw\nproject/python-moved/child rw'
        equivalent = '\n'.join([relative, *[f'project/redundant-{index} rw' for index in range(300)]])
        note = await self.execute(HEAVY, paths=equivalent, context='Move a folder across equivalent access declarations',
                                  script='os.rename("project/python", "project/python-moved")')
        self.assertTrue((root / 'python-moved/child/marker.txt').is_file(), note)
        root_text = root.as_posix()
        note = await self.execute(SHELL, paths=f'{root_text} rw\nproject/shell/child rw\nproject/shell-moved/child rw',
                                  commands='mv', line=f'mv "{root_text}/shell" "{root_text}/shell-moved"',
                                  context='Move with redundant boundaries on both sides')
        self.assertTrue((root / 'shell-moved/child/marker.txt').is_file(), note)

        await self.execute(HEAVY, paths='project rw\nproject/python-moved/child r',
                           script='os.rename("project/python-moved", "project/python-final")',
                           context='A move must respect a narrower source boundary')
        self.assertTrue((root / 'python-moved/child/marker.txt').is_file())
        await self.execute(SHELL, paths='project rw\nproject/shell-moved/child r', commands='rm',
                           line=f'rm -r "{root_text}/shell-moved"',
                           context='A recursive removal must respect a narrower boundary')
        self.assertTrue((root / 'shell-moved/child/marker.txt').is_file())

    async def test_heavy_reports_the_limit_after_compacting_effective_rules(self):
        self.with_path_right('project rw')
        paths = '\n'.join(f'project/folder-{index} r' for index in range(256))
        result = await self.execute(HEAVY, paths=paths, script='print("body was started")',
                                    context='The protocol limit includes the built-in rules')
        self.assertIn('more than 256 effective file rules', result)
        self.assertNotIn('body was started', result)

    async def test_read_only_boundary_and_deeper_write_are_effective_in_both_tools(self):
        self.with_path_right('project rw')
        root = self.workspace / 'project'
        (root / 'temp/deep').mkdir(parents=True)
        paths = 'project rw, project/temp r; project/temp/deep rw'
        script = ('with open("project/temp/deep/heavy.txt", "w") as f:\n    f.write("written")\n'
                  'with open("project/temp/denied-heavy.txt", "w") as f:\n    f.write("forbidden")')
        await self.execute(HEAVY, script=script, paths=paths, context='Deep write succeeds and its parent denies writing')
        self.assertTrue((root / 'temp/deep/heavy.txt').is_file())
        self.assertFalse((root / 'temp/denied-heavy.txt').exists())
        absolute = root.as_posix()
        line = f'echo written > "{absolute}/temp/deep/shell.txt"; echo forbidden > "{absolute}/temp/denied-shell.txt"'
        await self.execute(SHELL, commands='echo', line=line, paths=paths, context='Respect both nested permission modes')
        self.assertTrue((root / 'temp/deep/shell.txt').is_file())
        self.assertFalse((root / 'temp/denied-shell.txt').exists())

    async def test_narrow_paths_pass_through_actual_archive_grants(self):
        folder = self.workspace / 'zip сиквенсы'
        folder.mkdir()
        archive = folder / 'Пролёт у камеры, кадры 0000–0001 (.zip)'
        archive.write_bytes(zip_bytes({'Пролёт/frame0000.png': b'frame', 'Пролёт/frame0001.png': b'frame'}))
        sibling = self.workspace / 'other'
        sibling.mkdir()
        (sibling / 'no.txt').write_text('unlisted', encoding='utf8')
        path = archive.relative_to(self.workspace).as_posix()
        listing = (f'import zipfile\nwith zipfile.ZipFile("{path}") as z:\n    names = z.namelist()\n'
                   'print(names)\nprint(os.path.isfile("other/no.txt"))')
        answer = await self.execute(HEAVY, packages='Archives', paths='zip сиквенсы r', script=listing,
                                    context='List the two frames and test adjacent visibility')
        self.assertIn('frame0001.png', answer)
        self.assertIn('False', answer)

        answer = await self.execute(HEAVY, packages='Archives', script=listing,
                                    context='An omitted path uses the permitted workspace by default')
        self.assertIn('frame0001.png', answer)
        self.assertIn('True', answer)
        scripts = importlib.import_module('modules.typhon_heavy.state').SETTINGS.scripts
        self.addCleanup(setattr, scripts, 'auto_working_dir', scripts.auto_working_dir)
        scripts.auto_working_dir = False
        answer = await self.execute(HEAVY, packages='Archives', script='# no paths\n' + listing,
                                    context='Archives with no declared disk paths')
        self.assertIn('No disk paths were declared in paths.', answer)
        answer = await self.execute(HEAVY, paths='zip сиквенсы r', script='# no package\n' + listing,
                                    context='A disk grant does not provide the Archives facade')
        self.assertIn("module 'zipfile' is not available here", answer)
        probe = f'print(os.path.isfile("{path}"))'
        answer = await self.execute(HEAVY, script=probe, paths='zip сиквенсы r',
                                    context='The same file is visible with an explicit path alone')
        self.assertIn('True', answer)
        answer = await self.execute(HEAVY, script='# no declarations\n' + probe,
                                    context='Disk visibility with zero declarations')
        self.assertIn('False', answer)
        answer = await self.execute(HEAVY, packages='Archives', paths='zip сиквенсы r',
                                    script=listing.replace('Пролёт у камеры', 'Несуществующий архив'),
                                    context='An ordinary missing file with an explicit path')
        self.assertNotIn('No disk paths were declared', answer)

        write = 'with open("zip сиквенсы/blocked.txt", "w") as f:\n    f.write("must not write")'
        await self.execute(HEAVY, paths=f'{folder.as_posix()} r', script=write,
                           context='A read-only declaration cannot write')
        self.assertFalse((folder / 'blocked.txt').exists())

        shell_list = f'7z l "{archive.as_posix()}"'
        answer = await self.execute(SHELL, commands='7z', paths=f'list:\n{folder.as_posix()} r; other r',
                                    line=shell_list, context='List the same archive via SafeShell')
        self.assertIn('frame0001.png', answer)
        unlisted = sibling / 'outside.zip'
        unlisted.write_bytes(zip_bytes({'unlisted-member.txt': b'unlisted'}))
        answer = await self.execute(SHELL, commands='7z', paths='zip сиквенсы r',
                                    line=f'7z l "{unlisted.as_posix()}"', context='Adjacent undeclared folder')
        self.assertNotIn('unlisted-member.txt', answer)
        answer = await self.execute(SHELL, commands='7z', paths='zip сиквенсы r',
                                    line=shell_list + ' | tail', context='The command tail was not declared')
        self.assertIn('`tail` is not among the commands enabled', answer)

        outside = self.workspace.parent / (self.workspace.name + '-outside')
        await self.execute(HEAVY, packages='Archives', paths=f'list:\nzip сиквенсы rw, "{outside}" r',
                           script=write.replace('blocked.txt', 'did-run.txt'),
                           context='The second declared folder is outside the grant')
        self.assertIn('line 2, column 18', '\n'.join(self.explained))
        self.assertFalse((folder / 'did-run.txt').exists())

    async def test_inline_boundaries_and_quoted_literal_names(self):
        for name in ('shots', 'final', 'shots r, final', 'shots r; final'):
            folder = self.workspace / name
            folder.mkdir()
            (folder / 'file.txt').write_text(name, encoding='utf8')
        script = ('names = ["shots", "final", "shots r, final", "shots r; final"]\n'
                  'print([os.path.isfile(p + "/file.txt") for p in names])')
        for index, (paths, expected) in enumerate((
            ('shots r, final r', '[True, True, False, False]'),
            ('shots r; final r', '[True, True, False, False]'),
            ('"shots r; final" r', '[False, False, False, True]'),
            ('list:\r\nshots r, final r;', '[True, True, False, False]'),
            ('list:\n"shots r, final" r', '[False, False, True, False]'),
        )):
            with self.subTest(paths=paths):
                answer = await self.execute(HEAVY, paths=paths, script=f'# case {index}\n{script}',
                                            context='Check which path each grammar grants')
                self.assertIn(expected, answer)

    async def test_unavailable_file_does_not_reveal_existence(self):
        self.with_path_right('project rw')
        folder = self.workspace / 'project'
        folder.mkdir()
        secret = folder / 'private.txt'
        paths = 'project/input r; project/out rw'
        for tool in (HEAVY, SHELL):
            if tool == HEAVY:
                source = {'script': 'try:\n    open("project/private.txt").read()\n'
                                    'except FileNotFoundError as e:\n    print(str(e))'}
            else:
                source = {'commands': 'cat', 'line': f'cat "{secret.as_posix()}"'}
            missing = await self.execute(tool, paths=paths, context='Read an unavailable file', **source)
            secret.write_text('private content', encoding='utf8')
            hidden = await self.execute(tool, paths=paths, context='Read the same unavailable file again', **source)
            secret.unlink()
            # Heavy varies the language reminder independently for each call.
            self.assertIn('private.txt', missing)
            self.assertEqual(missing.split('\n\n')[0], hidden.split('\n\n')[0])
            self.assertNotIn('private content', hidden)

    async def test_malformed_inline_record_reports_its_position(self):
        for name in (HEAVY, SHELL):
            for header, line_number in (('', 1), ('list:\n', 2)):
                start = len(self.explained)
                args = ({'script': 'open("control", "w")'} if name == HEAVY
                        else {'line': '7z', 'commands': '7z'})
                await self.execute(name, paths=header + 'first r; second rx', context='Check the bad mode', **args)
                detail = '\n'.join(self.explained[start:])
                self.assertIn(f'line {line_number}, column 10', detail)
                self.assertIn("'rx'", detail)
                self.assertIn("'second'", detail)
        self.assertFalse((self.workspace / 'control').exists())
