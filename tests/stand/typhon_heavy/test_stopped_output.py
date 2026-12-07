# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановка настоящего run_python через распознаватель и заполнение его слота пересылкой."""
import asyncio
import importlib
import shutil
from pathlib import Path
from types import SimpleNamespace

from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.snapshots import CaptureSettings
from kernel.tools import STOP_UNLOADED, TOOL_FINISHED
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.recognizer._support import RecognizerStandCase, as_module

TOOL = 'run_python'
MODULES = ('files', 'forwarding', 'recognizer', 'typhon_heavy')
LOOP = '\nwhile True:\n    pass'


class StoppedOutputTest(RecognizerStandCase):
    def load_modules(self):
        self.workspace = Path(self.tmp_dir('stop-work-')).resolve()
        modules = Path(self.tmp_dir('stop-modules-'))
        for name in MODULES:
            shutil.copytree(Path(ROOT) / 'modules' / name, modules / name,
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = modules / 'files' / 'settings.toml'
        settings.write_text(settings.read_text(encoding='utf8').replace(
            'override = ""', f'override = "{self.workspace.as_posix()}"', 1), encoding='utf8')
        load_modules(self.kernel, str(modules), {name: {'critical': True} for name in MODULES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.worker = self.agent()
        self.right(self.worker, TOOL)
        self.finished = self.collect(self.kernel, TOOL_FINISHED, module='watch-stop')
        self.heavy = importlib.import_module('modules.typhon_heavy.state')
        self.assertTrue(await self.wait_for(lambda: self.heavy.CATALOG is not None))

    def slots(self):
        return [message for message in self.feed(self.worker) if self.meta_of(message).get('answer') is True]

    async def launch_script(self, script, **arguments):
        previous = len(self.slots())
        call = self.kernel.kernel_generate_tool_call_text_atomic(TOOL, (('script', script), *arguments.items()))
        self.say(self.worker, call)
        self.assertTrue(await self.wait_for(lambda: len(self.slots()) > previous))
        return self.slots()[previous]

    async def wait_print(self, slot, marker):
        def printed():
            if not self.acts.kernel_activity_exists_atomic(slot.author):
                return False
            return any(marker in self.text_of(message) for message in self.feed(slot.author)[1:])

        self.assertTrue(await self.wait_for(printed, seconds=6), self.slots())
        answer = next(message for message in self.slots() if message.id == slot.id)
        self.assertFalse(answer.chunks)

    async def answer(self, slot, reason=None):
        await self.wait_gone(self.kernel, slot.author)
        if reason is not None:
            self.assertEqual([event.stop_reason for event in self.finished if event.activity_id == slot.author],
                             [reason])
        gathered = [message for message in self.slots() if message.author == slot.author]
        self.assertEqual([message.id for message in gathered], [slot.id])
        self.assertTrue(gathered[0].chunks)
        return gathered[0]

    async def cancel(self, slot):
        with as_module('tester'):
            await self.acts.kernel_delete_activity_async(slot.author)
        return await self.answer(slot, 'cancelled')

    @staticmethod
    def output(message, kind='stdout'):
        return [chunk.text for chunk in message.chunks
                if chunk.meta.try_get(AREA_GLOBAL, 'script_output') == (True, kind)]

    async def test_feed_inputs_bind_original_ids_to_the_placed_files(self):
        with as_module('tester'):
            files = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin', identifier=new_identifier_with_custom_tail(ChunkId, 'scene'))
                for data in (b'first', b'second')]
        a, b = [item.attachment_reference for item in files]
        script = (f'print(attachment_filenames[{a!r}]); print(attachment_filenames[{b!r}])\n'
                  f'with open(feed_attachments_dir + "/" + attachment_filenames[{a!r}], "rb") as f:\n'
                  '    print(f.read().decode())\n'
                  f'with open(output_dir + "/" + attachment_filenames[{b!r}], "rb") as f:\n'
                  '    print(f.read().decode())')
        # A direct kernel call also accepts objects which have no previous message in the caller's lineage.
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, self.worker, TOOL, (('script', script), ('attachments', tuple(files))))
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text'))
        self.assertIn('scene.bin\nscene (2).bin\nfirst\nsecond', text)

    async def test_later_message_cannot_steal_a_selected_projection_name(self):
        def binary(stem, extension, data):
            with as_module('tester'):
                return self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                    data, extension=extension, identifier=new_identifier_with_custom_tail(ChunkId, stem))

        first = binary('sample', 'md', b'first')
        second = binary('sample.md', '__missing_extension__', b'selected')
        later = binary('sample.md (2)', '__missing_extension__', b'later')
        script = (f'name = attachment_filenames[{second.attachment_reference!r}]\n'
                  'with open(feed_attachments_dir + "/" + name, "rb") as f:\n'
                  '    print(name, f.read().decode())')
        channel = importlib.import_module('modules.typhon_heavy.channel')
        read = channel.OPERATIONS['read']
        added = False

        async def append_before_read(path, offset, size):
            nonlocal added
            if not added:
                with as_module('tester'):
                    self.acts.kernel_add_message_atomic(tool, Message((later,), author=self.worker))
                added = True
            return await read(path, offset, size)

        channel.OPERATIONS['read'] = append_before_read
        self.addCleanup(channel.OPERATIONS.__setitem__, 'read', read)
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, self.worker, TOOL, (('script', script), ('attachments', (first, second))))
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text'))
        self.assertTrue(added)
        self.assertIn('sample.md (2) selected', text)

    async def test_projected_variable_names_are_reserved(self):
        runner = importlib.import_module('modules.typhon_heavy.tools.run_python')
        for name in ('feed_attachments_dir', 'attachment_filenames', 'output_dir'):
            slot = await self.launch_script('print("unexpected")', inputs=f'{name}: unusable')
            answer = await self.answer(slot)
            self.assertIn(name, self.text_of(answer))
            self.assertFalse(self.output(answer))
            package = SimpleNamespace(entries=((name, 'Class'),))
            self.assertIn(name, runner._name_taken((), (package,), True))

    async def test_timeout_attaches_latest_complete_line_to_the_original_slot(self):
        self.heavy.SETTINGS.limits.max_console_chars = 32
        self.tools.set_module_timeout_overrides('typhon_heavy', {TOOL: 3})
        slot = await self.launch_script('print("prefix" * 32)\nprint("latest complete stage")\n'
                                        'print("unfinished", end="")' + LOOP)
        await self.wait_print(slot, 'unfinished')
        answer = await self.answer(slot, 'timeout')
        self.assertEqual(self.output(answer), ['latest complete stage'])
        self.assertIn('Last script output', self.text_of(answer))
        self.assertTrue(self.meta_of(answer).get('import'))
        self.assertEqual(self.meta_of(answer).get('compress.disable'), 0)
        self.assertEqual(self.output(answer, 'value'), [])

    async def test_parallel_cancellations_keep_their_output_and_actual_file_effects(self):
        (self.workspace / 'source.txt').write_text('rename me', encoding='utf8')
        first = await self.launch_script('os.rename("source.txt", "moved.txt")\n'
                                         'print("renamed first file")' + LOOP,
                                         paths=f'{self.workspace.as_posix()} rw')
        second = await self.launch_script('print("other call", end="")' + LOOP)
        await self.wait_print(first, 'renamed first file')
        await self.wait_print(second, 'other call')
        warm = await self.launch_script('"warm a spare worker"')
        self.assertEqual(self.output(await self.answer(warm), 'value'), ['warm a spare worker'])
        answer = await self.cancel(first)
        self.assertEqual(self.output(answer), ['renamed first file'])
        self.assertIn('Before retrying', self.text_of(answer))
        self.assertTrue((self.workspace / 'moved.txt').is_file())
        self.assertFalse((self.workspace / 'source.txt').exists())
        answer = await self.cancel(second)
        self.assertEqual(self.output(answer), ['other call'])
        self.assertNotIn('Before retrying', self.text_of(answer))

        following = await self.launch_script('print("warm output")\n"normal value"')
        regular = await self.answer(following)
        self.assertEqual(self.output(regular), ['warm output\n'])
        self.assertEqual(self.output(regular, 'value'), ['normal value'])
        self.assertNotIn('Last script output', self.text_of(regular))

    async def test_failed_script_reports_only_observed_mutations(self):
        paths = f'{self.workspace.as_posix()} rw'
        (self.workspace / 'source.txt').write_text('keep the contents', encoding='utf8')
        changing = await self.launch_script('os.rename("source.txt", "changed.txt")\n1 / 0', paths=paths)
        answer = await self.answer(changing)
        self.assertIn('Before retrying', self.text_of(answer))
        self.assertTrue((self.workspace / 'changed.txt').is_file())
        self.assertFalse((self.workspace / 'source.txt').exists())

        for script in (
            '1 / 0',
            'print(open("changed.txt").read())\n1 / 0',
            'os.rename("missing.txt", "new.txt")',
            'with open("absent-parent/new.txt", "w") as f:\n    f.write("no parent")',
            'broken = (',
        ):
            with self.subTest(script=script):
                slot = await self.launch_script(script, paths=paths)
                answer = await self.answer(slot)
                self.assertNotIn('Before retrying', self.text_of(answer))

    async def test_worker_reported_stop_keeps_the_ordinary_stdout_block(self):
        self.heavy.SETTINGS.limits.serotonin = 300_000
        slot = await self.launch_script('print("step before burnout")' + LOOP)
        answer = await self.answer(slot)
        self.assertEqual(self.output(answer), ['step before burnout\n'])
        self.assertNotIn('Last script output', self.text_of(answer))
        self.assertEqual(self.output(answer, 'value'), [])

    async def test_cancellation_can_report_an_in_flight_mutation_without_stdout(self):
        (self.workspace / 'inflight.txt').write_text('rename before reply', encoding='utf8')
        channel = importlib.import_module('modules.typhon_heavy.channel')
        operations = channel.OPERATIONS
        rename = operations['rename']
        entered = asyncio.Event()

        async def held_rename(source, target):
            await rename(source, target)
            entered.set()
            await asyncio.Event().wait()

        operations['rename'] = held_rename
        self.addCleanup(operations.__setitem__, 'rename', rename)
        slot = await self.launch_script('os.rename("inflight.txt", "inflight-moved.txt")',
                                        paths=f'{self.workspace.as_posix()} rw')
        await asyncio.wait_for(entered.wait(), 6)
        answer = await self.cancel(slot)
        self.assertIn('Before retrying', self.text_of(answer))
        self.assertEqual(self.output(answer), [])
        self.assertTrue((self.workspace / 'inflight-moved.txt').is_file())

    async def test_published_file_travels_with_stop_group(self):
        slot = await self.launch_script('with open(output_dir + "/kept.txt", "w") as f:\n    f.write("kept contents")\n'
                                        'print("published file")' + LOOP)
        await self.wait_print(slot, 'published file')
        answer = await self.cancel(slot)
        self.assertEqual(self.output(answer), ['published file'])
        self.assertIn('Before retrying', self.text_of(answer))
        file = next(chunk for chunk in answer.chunks if chunk.visible_name == 'kept.txt')
        self.assertEqual(await file.read_all_async(), b'kept contents')
        self.assertTrue(self.meta_of(answer).get('import'))

    async def test_zero_limit_and_external_removal_publish_no_stdout_group(self):
        self.heavy.SETTINGS.limits.max_stop_console_chars = 0
        slot = await self.launch_script('print("disabled output group")' + LOOP)
        await self.wait_print(slot, 'disabled output group')
        answer = await self.cancel(slot)
        self.assertNotIn('Last script output', self.text_of(answer))
        self.assertEqual(self.output(answer), [])

        self.heavy.SETTINGS.limits.max_stop_console_chars = 1024
        removed = await self.launch_script('print("externally removed")' + LOOP)
        await self.wait_print(removed, 'externally removed')
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(removed.author)
        await self.tools.wait_execution_gone_async(removed.author)
        answer = await self.answer(removed)
        self.assertEqual(self.output(answer), [])
        self.assertNotIn('Last script output', self.text_of(answer))

    async def test_unloaded_stop_reason_skips_group(self):
        slot = await self.launch_script('print("unloading")' + LOOP)
        await self.wait_print(slot, 'unloading')
        with as_module('tester'):
            self.tools.kernel_stop_tool_executions_of_atomic('typhon_heavy', STOP_UNLOADED)
        answer = await self.answer(slot, STOP_UNLOADED)
        self.assertEqual(self.output(answer), [])
        self.assertNotIn('Last script output', self.text_of(answer))

    async def test_snapshot_replacement_aborts_without_late_output_group(self):
        slot = await self.launch_script('print("before world replacement")' + LOOP)
        await self.wait_print(slot, 'before world replacement')
        with as_module('tester'):
            snapshots = self.kernel.snapshots
            capture = snapshots.kernel_create_capture_context_atomic(CaptureSettings())
            try:
                frame = await capture.capture_frame_async()
            finally:
                snapshots.kernel_release_capture_context_atomic(capture)
            materialized = await snapshots.kernel_materialize_snapshot_async(frame)
            snapshots.kernel_set_snapshot_long_atomic(materialized)
        answer = await self.answer(slot)
        self.assertIn('restart', self.text_of(answer))
        self.assertEqual(self.output(answer), [])
        self.assertNotIn('Last script output', self.text_of(answer))

    def test_tail_handles_split_utf8_crlf_blank_lines_and_right_edge(self):
        output_class = importlib.import_module('modules.typhon_heavy.tools.run_python')._Output
        activity = SimpleNamespace(feed=SimpleNamespace(add_message_atomic=lambda message: None))
        output = output_class(activity, 5, 100)
        data = 'кадр!\r\n'.encode('utf8')
        for byte in data:
            output(bytes((byte,)))
        output(b' \t\r\n' * 50)
        output(b'pending')
        self.assertEqual(output.stop_block(), [('кадр!', 'stdout')])
        output(b'\n' + (b'x' * 30000) + b'tail\r\n')
        self.assertEqual(output.stop_block(), ['…\n', ('ail', 'stdout')])

        no_line = output_class(activity, 100, 10)
        no_line(b' \t\npartial')
        self.assertEqual(no_line.stop_block(), [('partial', 'stdout')])
        blank = output_class(activity, 100, 10)
        blank(b' \n\t\r\n ')
        self.assertEqual(blank.stop_block(), [])
