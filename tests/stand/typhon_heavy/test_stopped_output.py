# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановка настоящего run_python через распознаватель и заполнение его слота пересылкой."""
import asyncio
import importlib
import shutil
from pathlib import Path

from kernel.entities.chunks import TextChunk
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
                data, extension='bin', id_tail='scene')
                for data in (b'first', b'second')]
        a, b = [item.attachment_reference for item in files]
        script = (f'names = [attachment_filenames[{a!r}], attachment_filenames[{b!r}]]\n'
                  'with open(feed_attachments_dir + "/" + names[0], "rb") as f:\n'
                  '    names.append(f.read().decode())\n'
                  'with open(feed_attachments_dir + "/" + names[1], "rb") as f:\n'
                  '    names.append(f.read().decode())\n'
                  '"\\n".join(names)')
        # A direct kernel call also accepts objects which have no previous message in the caller's lineage.
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, self.worker, TOOL, (('script', script), ('attachments', tuple(files))))
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text'))
        self.assertIn('scene.bin\nscene (2).bin\nfirst\nsecond', text)

    async def test_repeated_references_keep_positions_and_distinguish_shared_bodies(self):
        with as_module('tester'):
            a, b = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin', id_tail='План')
                    for data in (b'first', b'second')]
            copy = self.acts.kernel_copy_chunk_atomic(a)
            empty = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'', extension='bin', id_tail='empty')
            note = TextChunk('строка\nс пробелом ', id_tail='note')
            blank = TextChunk('', id_tail='note')
            self.acts.kernel_add_message_atomic(self.worker, Message((a, b, note, copy, empty, blank)))
        self.assertNotEqual(a.id, copy.id)
        self.assertEqual(a.body_token, copy.body_token)
        for selected in ((a, b, a), (b, note, b, copy, a, empty, blank, note, copy)):
            ids = [chunk.attachment_reference for chunk in selected]
            binary = list(dict.fromkeys(c.attachment_reference for c in selected if not isinstance(c, TextChunk)))
            script = (f'assert [item["id"] for item in attachments] == {ids!r}\n'
                      f'assert list(attachment_filenames) == {binary!r}\n'
                      'for item in attachments:\n'
                      '    ref = item["id"]\n'
                      '    if "path" in item:\n'
                      '        name = attachment_filenames[ref]\n'
                      '        assert item["path"] == feed_attachments_dir + "/" + name\n'
                      '        with open(item["path"], "rb") as f:\n'
                      '            publish_result(name, f.read().decode(), end="")\n'
                      '    else:\n'
                      '        publish_result(len(item["text"]), end="")\n'
                      '"done"')
            answer = await self.answer(await self.launch_script(script, attachments=selected))
            self.assertEqual(self.output(answer, 'value'), ['done'], self.text_of(answer))
            chunks = [c.text for c in answer.chunks if hasattr(c, 'text')]
            lines = ''.join(chunks[chunks.index('Script results:') + 1:]).splitlines()
            if len(selected) == 3:
                self.assertEqual(lines, ['План.bin first', 'План (2).bin second', 'План.bin first'])
            else:
                self.assertEqual(lines, ['План.bin second', str(len(note.text)), 'План.bin second',
                                         'План (2).bin first', 'План (3).bin first', 'empty.bin ', '0',
                                         str(len(note.text)), 'План (2).bin first'])

    async def test_a_missing_id_cannot_be_replaced_by_an_identical_file(self):
        with as_module('tester'):
            selected = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'same', extension='bin', id_tail='input')
            other = self.acts.kernel_copy_chunk_atomic(selected)
        self.assertEqual(selected.body_token, other.body_token)
        await self.check_replaced_input(selected, other)

    async def test_a_missing_text_id_cannot_be_replaced_by_identical_text(self):
        await self.check_replaced_input(TextChunk('same', id_tail='note'), TextChunk('same', id_tail='note'))

    async def check_replaced_input(self, selected, other):
        self.assertNotEqual(selected.id, other.id)

        async def change_placement():
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            message = activity.feed.snapshot_non_atomic().messages[0]
            chunks = tuple(other if chunk.id == selected.id else chunk for chunk in message.chunks)
            self.acts.kernel_exchange_message_content_atomic(activity.id, message.id, chunks)
            return True

        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-inputs')
        tool = self.launch(self.kernel, self.worker, TOOL,
                           (('script', 'print("unexpected")'), ('attachments', (selected,))),
                           launch_check=change_placement)
        await self.wait_gone(self.kernel, tool)
        answer = next(event.last_message for event in endings if event.activity_id == tool)
        text = ''.join(c.text for c in answer.chunks_non_atomic() if isinstance(c, TextChunk))
        self.assertIn('Selected inputs no longer match', text)
        self.assertNotIn('unexpected', text)

    async def test_later_message_cannot_steal_a_selected_projection_name(self):
        def binary(stem, extension, data):
            with as_module('tester'):
                return self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                    data, extension=extension, id_tail=stem)

        first = binary('sample', 'md', b'first')
        second = binary('sample.md', '__missing_extension__', b'selected')
        later = binary('sample.md (2)', '__missing_extension__', b'later')
        script = (f'name = attachment_filenames[{second.attachment_reference!r}]\n'
                  'with open(feed_attachments_dir + "/" + name, "rb") as f:\n'
                  '    data = f.read().decode()\nname + " " + data')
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
        for name in ('feed_attachments_dir', 'attachment_filenames', 'publish_result'):
            slot = await self.launch_script('print("unexpected")', inputs=f'{name}: unusable')
            answer = await self.answer(slot)
            self.assertIn(name, self.text_of(answer))
            self.assertFalse(self.output(answer))
            self.assertIn(name, runner._name_taken((), {name}, projected=True, selected=False))
        self.assertIn('attachments', runner._name_taken((), {'attachments'}, projected=False, selected=True))
        self.assertIsNone(runner._name_taken((), {'attachments'}, projected=True, selected=False))

    async def test_attachments_default_and_legacy_input_do_not_shadow_selected_items(self):
        answer = await self.answer(await self.launch_script('attachments'))
        self.assertEqual(self.output(answer, 'value'), ['[]'])
        answer = await self.answer(await self.launch_script('attachments', inputs='attachments: legacy'))
        self.assertEqual(self.output(answer, 'value'), ['legacy'])
        with as_module('tester'):
            selected = TextChunk('selected')
            self.acts.kernel_add_message_atomic(self.worker, Message((selected,)))
        slot = await self.launch_script('print("unexpected")', inputs='attachments: legacy', attachments=(selected,))
        answer = await self.answer(slot)
        self.assertIn('attachments', self.text_of(answer))
        self.assertFalse(self.output(answer))

    async def test_selected_input_ids_are_fresh_without_inheriting_script_output(self):
        with as_module('tester'):
            original = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'old', extension='pdf')
            original.meta.set(AREA_GLOBAL, 'script_output', 'value')
            note = TextChunk('x' * 20001)
            note.meta.set(AREA_GLOBAL, 'script_output', 'value')
            self.acts.kernel_add_message_atomic(self.worker, Message((original, note)))
        slot = await self.launch_script(
            'print(attachment=1)\npublish_result(attachment=0)\npublish_result(attachment=1)\n'
            'publish_result(attachment=2)\n"actual value"', attachments=(original, note, original))
        answer = await self.answer(slot)
        self.assertEqual(self.output(answer, 'value'), ['actual value'])
        linked = [c for c in answer.chunks if not isinstance(c, TextChunk)]
        self.assertEqual(len(linked), 2, self.text_of(answer)[:180])
        self.assertEqual(len({original.id, *(c.id for c in linked)}), 3)
        self.assertTrue(all(c.body_token == original.body_token and c.extension == 'pdf' for c in linked))
        self.assertTrue(original.meta.has(AREA_GLOBAL, 'script_output'))
        row, = [c for c in answer.chunks if isinstance(c, TextChunk) and c.text == note.text]
        self.assertNotEqual(row.id, note.id)
        without = await self.answer(await self.launch_script('publish_result(attachment=0)'))
        self.assertIn('no selected attachment', self.text_of(without))

    async def test_unfinished_frame_does_not_survive_cancellation_or_reuse(self):
        await self.cancel_transfer('publish_result(b"x" * 1048577, end="")')

    async def test_cancel_file_after_its_bytes_before_eof_keeps_only_complete_publications(self):
        (self.workspace / 'Report.csv').write_bytes(b'report')
        await self.cancel_transfer('publish_result(file="Report.csv")')

    async def cancel_transfer(self, second):
        channel = importlib.import_module('modules.typhon_heavy.channel')
        original = channel.serve
        waiting, release = asyncio.Event(), asyncio.Event()

        async def hold_frame(request, effects=None, output=None):
            answer = await original(request, effects, output)
            if output is not None and output.pending is not None and output.pending.tell() > 0:
                waiting.set()
                await release.wait()
            return answer

        channel.serve = hold_frame
        self.addCleanup(setattr, channel, 'serve', original)
        try:
            slot = await self.launch_script('publish_result(b"ok", end="")\n' + second)
            await asyncio.wait_for(waiting.wait(), 10)
            answer = await self.cancel(slot)
        finally:
            release.set()
        files = [c for c in answer.chunks if not isinstance(c, TextChunk)]
        self.assertEqual([bytes(await c.read_all_async()) for c in files], [b'ok'])
        other = await self.answer(await self.launch_script('publish_result(b"new", end="")'))
        files = [c for c in other.chunks if not isinstance(c, TextChunk)]
        self.assertEqual([bytes(await c.read_all_async()) for c in files], [b'new'])

    async def test_memory_result_and_legacy_draft_are_independent(self):
        (self.workspace / 'on-disk.txt').write_text('visible on disk', encoding='utf8')
        self.heavy.SETTINGS.scripts.auto_working_dir = False
        self.heavy.SETTINGS.scripts.auto_system_fonts = False
        script = """import os
assert not os.path.exists("on-disk.txt")
assert not os.path.exists(feed_attachments_dir + "/temp")
publish_result(b"first", id_tail="isolated")
print("draft ready")""" + LOOP
        slot = await self.launch_script(script)
        await self.wait_print(slot, 'draft ready')
        directory = '/mnt/attachments_in_feed_as_files/' + slot.author.value
        path = directory + '/temp/isolated.bin'
        with as_module('tester'):
            old = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'old')
            draft = Message((old,))
            draft.meta.set_many(AREA_GLOBAL, [('files.draft', 'isolated.bin'), ('no_forward', True)])
            self.acts.kernel_add_message_atomic(slot.author, draft)
        with as_module('tester'):
            ordinary = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'ordinary', extension='bin', id_tail='share')
            self.acts.kernel_add_message_atomic(slot.author, Message((ordinary,)))
        check = f'''import os
assert not os.path.exists("{path}")
try:
    open("{path}", "rb")
except FileNotFoundError:
    pass
else:
    raise ValueError("private data visible")
'''
        sibling = await self.answer(await self.launch_script(check + '"sibling ok"'))
        self.assertEqual(self.output(sibling, 'value'), ['sibling ok'], self.text_of(sibling))
        endings = self.collect(self.kernel, 'before_kernel_delete_activity_atomic', module='observe-child')
        child_code = check + f'''assert "temp" not in os.listdir("{directory}")
assert open("{directory}/share.bin", "rb").read() == b"ordinary"
"child ok"'''
        child = self.launch(self.kernel, slot.author, TOOL, (('script', child_code),))
        await self.wait_gone(self.kernel, child)
        answer = next(event.last_message for event in endings if event.activity_id == child)
        self.assertIn('child ok', ''.join(c.text for c in answer.chunks_non_atomic() if hasattr(c, 'text')))
        answer = await self.cancel(slot)
        files = [c for c in answer.chunks if not isinstance(c, TextChunk)]
        self.assertEqual([bytes(await c.read_all_async()) for c in files], [b'first'])
        self.assertNotIn('draft ready', self.text_of(answer))
        later = await self.answer(await self.launch_script(check + '"later ok"'))
        self.assertEqual(self.output(later, 'value'), ['later ok'], self.text_of(later))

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
        self.assertEqual(self.output(regular), [])
        self.assertNotIn('warm output', self.text_of(regular))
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

    async def test_worker_reported_stop_keeps_print_local(self):
        self.heavy.SETTINGS.limits.serotonin = 300_000
        slot = await self.launch_script('print("step before burnout")' + LOOP)
        answer = await self.answer(slot)
        self.assertEqual(self.output(answer), [])
        self.assertNotIn('step before burnout', self.text_of(answer))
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
        slot = await self.launch_script('publish_result(b"kept contents", id_tail="kept", extension="txt")\n'
                                        'print("published file")' + LOOP)
        await self.wait_print(slot, 'published file')
        answer = await self.cancel(slot)
        self.assertEqual(self.output(answer), [])  # после явной публикации локальный print не пересылается
        self.assertNotIn('Before retrying', self.text_of(answer))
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
        slot = await self.launch_script('publish_result(b"complete", end="")\nprint("before world replacement")' + LOOP)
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
        files = [c for c in answer.chunks if not isinstance(c, TextChunk)]
        self.assertEqual([bytes(await c.read_all_async()) for c in files], [b'complete'])
        self.assertEqual(self.output(answer), [])
        self.assertNotIn('Last script output', self.text_of(answer))

    def test_tail_handles_split_crlf_blank_lines_and_right_edge(self):
        output_class = importlib.import_module('modules.typhon_heavy.tools.run_python')._Output
        output = output_class(5, 100)
        for char in 'кадр!\r\n':
            output.record(char)
        output.record(' \t\r\n' * 50)
        output.record('pending')
        self.assertEqual(output.stop_block(), [('кадр!', 'stdout')])
        output.record('\n' + ('x' * 30000) + 'tail\r\n')
        self.assertEqual(output.stop_block(), ['…\n', ('ail', 'stdout')])

        no_line = output_class(100, 10)
        no_line.record(' \t\npartial')
        self.assertEqual(no_line.stop_block(), [('partial', 'stdout')])
        blank = output_class(100, 10)
        blank.record(' \n\t\r\n ')
        self.assertEqual(blank.stop_block(), [])
