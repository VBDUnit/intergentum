# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозная проверка прав через реальную запись I/P и живой мир.

> **Оснастка — не образец.**
"""
import asyncio
import os
import shutil
import tomllib

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.recorder._support import A, RecorderStandCase, as_activity


class AddressHistoryTest(RecorderStandCase):
    def load_recording_modules(self):
        folder = self.tmp_dir('modules-')
        with open(os.path.join(ROOT, 'modules_table.toml'), 'rb') as handle:
            shipped = tomllib.load(handle)
        table = {}
        for name in ('recorder', 'recognizer', 'basic_tools'):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__'))
            table[name] = shipped[name] if name == 'basic_tools' else {'critical': True}
        return load_modules(self.kernel, folder, table)

    def agent(self, emitter):
        with as_activity('tester', emitter, self.room_id):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def right(self, owner, constraint, *, tool='send_message', deny=False, extended=False):
        text = f'tool: {tool}\ndeny: true' if deny else (
            f'tool: {tool}\narguments:\n  target_activity_id:\n    constraint: |\n' +
            '\n'.join('      ' + line for line in constraint.splitlines()))
        message = Message((TextChunk(text),))
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'type', 'tool')
            if extended:
                message.meta.set(AREA_GLOBAL, 'extended_tool', True)
            self.acts.kernel_add_message_atomic(owner, message)
        return message.id

    def targets(self, sender, candidates, *, tool='send_message', **kwargs):
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                'recognizer', 'recognizer_tool_targets', sender, tool, 'target_activity_id', candidates,
                **kwargs)

    async def position(self, name, index):
        return await self.call('recorder_prepare_position', os.path.join(self.root_dir, name), index)

    async def new_frame(self, session, previous):
        self.assertTrue(await self.wait_for(lambda: session.frames > previous, 5))

    async def test_memory_reader_continues_without_changing_the_previous_position(self):
        name = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        frames = session.frames
        self.agent(self.root)
        await self.new_frame(session, frames)
        await self.call('recorder_stop_recording')
        last = len(self.files(name)) - 1
        target = {'at': last, 'epoch': session.index.epoch}
        initial = await self.call('gui_world_view_frames', name, None, dict(target, at=0), self.window)
        suffix = await self.call('gui_world_view_frames', name, initial['cursor'], target, self.window)
        reader = 'recorder_prepare_position_frames'
        before = await self.call(reader, initial['frames'])
        after = await self.call(reader, suffix['frames'], before)
        self.assertEqual(after, await self.position(name, last))
        self.assertEqual(before, await self.position(name, 0))
        self.assertGreater(len(after['activities']), len(before['activities']))
        self.assertIsNone(await self.call(reader, suffix['frames'], after), 'повторный P продолжает другой кадр')

    async def test_nearest_child_changes_without_editing_the_right(self):
        child = self.agent(self.root)
        grandchild = self.agent(child)
        self.right(self.root, 'assert: activity.is_nearest_child_agent_of_caller')
        name = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        candidates = (child, grandchild)
        self.assertEqual(self.targets(self.root, candidates), [child])
        before = await self.position(name, 0)
        frames = session.frames
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(child)
        await self.new_frame(session, frames)
        await self.call('recorder_stop_recording')
        after = await self.position(name, len(self.files(name)) - 1)
        live, older, newer = await asyncio.gather(
            asyncio.to_thread(self.targets, self.root, candidates),
            asyncio.to_thread(self.targets, self.root, candidates, world=before),
            asyncio.to_thread(self.targets, self.root, candidates, world=after))
        self.assertEqual(live, [grandchild])
        self.assertEqual(older, {'status': 'ok', 'targets': [child]})
        self.assertEqual(newer, {'status': 'ok', 'targets': [grandchild]})
        self.assertEqual(self.targets(self.root, (grandchild,), world=before), {'status': 'ok', 'targets': []})
        self.assertEqual(self.targets(grandchild, (self.root,), world=after), {'status': 'ok', 'targets': []})

        pieces = dict(before['activities'])
        del pieces[child.value]
        partial = dict(before, activities=pieces, selection=())
        self.assertEqual(self.targets(self.root, (grandchild,), world=partial)['status'], 'not_computable')

    async def test_globals_meta_and_right_removal_are_read_from_the_position(self):
        peer = self.agent(self.root)
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('target', peer.value)
        grant = self.right(self.root, 'assert: str.starts_with\nprefix: "{{global.target}}"')
        name = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        before = await self.position(name, 0)
        frames = session.frames
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('target', self.root.value)
        await self.new_frame(session, frames)
        after_global = await self.position(name, len(self.files(name)) - 1)
        frames = session.frames
        with as_module('tester'):
            self.acts.kernel_get_message_atomic(self.root, grant).meta.set(AREA_GLOBAL, 'type', 'system')
        await self.new_frame(session, frames)
        await self.call('recorder_stop_recording')
        after_meta = await self.position(name, len(self.files(name)) - 1)
        candidates = (self.root, peer)
        self.assertEqual(self.targets(self.root, candidates, world=before), {'status': 'ok', 'targets': [peer]})
        self.assertEqual(self.targets(self.root, candidates, world=after_global), {'status': 'ok', 'targets': [self.root]})
        self.assertEqual(self.targets(self.root, candidates, world=after_meta), {'status': 'ok', 'targets': []})
        self.assertEqual(self.targets(self.root, candidates), [])

    async def test_live_only_assertion_is_never_called_by_historical_check(self):
        def live_only(value):
            self.fail('историческая проверка запустила тело живого утверждения')

        with as_module('tester'):
            self.kernel.rules.kernel_register_assertion_atomic(
                'test.live_only', live_only, (), True, 'live only',
                prose={'ru': lambda _: 'живое', 'en': lambda _: 'live only'})
        self.right(self.root, 'assert: test.live_only')
        name = await self.call('recorder_start_recording')
        await self.call('recorder_stop_recording')
        world = await self.position(name, 0)
        result = self.targets(self.root, (self.root,), world=world)
        self.assertEqual(result['status'], 'not_computable')
        self.assertIn('test.live_only', result['reason'])

    async def test_recorded_ancestor_deny_overrides_delegated_right(self):
        child = self.agent(self.root)
        self.right(self.root, 'assert: const.true')
        self.right(child, 'assert: const.true', extended=True)
        name = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        before = await self.position(name, 0)
        frames = session.frames
        self.right(self.root, '', deny=True)
        await self.new_frame(session, frames)
        await self.call('recorder_stop_recording')
        after = await self.position(name, len(self.files(name)) - 1)
        self.assertEqual(self.targets(child, (self.root,), world=before), {'status': 'ok', 'targets': [self.root]})
        self.assertEqual(self.targets(child, (self.root,), world=after), {'status': 'ok', 'targets': []})
        self.assertEqual(self.targets(child, (self.root,)), [])

    async def test_position_time_and_missing_assertion_remain_distinguishable(self):
        self.right(self.root, 'assert: dt.now_asserts\ninner:\n  assert: dt.is_leap_year')
        peer = self.agent(self.root)
        self.right(peer, 'assert: test.does_not_exist')
        name = await self.call('recorder_start_recording')
        await self.call('recorder_stop_recording')
        world = await self.position(name, 0)
        when = world['time']
        leap = dict(world, time=when.replace(year=2024, month=1, day=1))
        regular = dict(world, time=when.replace(year=2025, month=1, day=1))
        self.assertEqual(self.targets(self.root, (peer,), world=leap), {'status': 'ok', 'targets': [peer]})
        self.assertEqual(self.targets(self.root, (peer,), world=regular), {'status': 'ok', 'targets': []})
        self.assertEqual(self.targets(self.root, (peer,), world=dict(world, time=None))['status'], 'not_computable')
        self.assertEqual(self.targets(peer, (self.root,), world=world)['status'], 'not_computable')

    async def test_historical_check_skips_known_async_trees(self):
        def no_sync(value):
            self.fail('историческая проверка вызвала синхронное тело асинхронного утверждения')

        async def no_async(value):
            self.fail('историческая проверка вызвала асинхронное утверждение')

        with as_module('tester'):
            self.kernel.rules.kernel_register_assertion_atomic(
                'test.async_only', no_sync, (), False, 'async only', can_run_sync=lambda value: False,
                body_async=no_async, prose={'ru': lambda _: 'асинхронное', 'en': lambda _: 'async only'})
        self.right(self.root, 'assert: test.async_only')
        name = await self.call('recorder_start_recording')
        await self.call('recorder_stop_recording')
        world = await self.position(name, 0)
        self.assertEqual(self.targets(self.root, (self.root,), world=world), {'status': 'ok', 'targets': [self.root]})

    async def test_historical_alias_and_direct_right_use_the_recorded_tool(self):
        async def unused(target_activity_id):
            self.fail('подсказка вызвала тул')

        child = self.agent(self.root)
        with as_module('tester'):
            self.kernel.tools.kernel_register_tool_atomic(
                'direct_mail', unused, {'ru': 'письмо', 'en': 'mail'}, (A('target_activity_id'),),
                aliases=('address_mail',), meta=(('only_direct_resolution', True),), default_timeout=0)
        self.right(self.root, 'assert: const.true', tool='address_mail')
        self.right(child, 'assert: const.true', tool='address_mail', extended=True)
        name = await self.call('recorder_start_recording')
        await self.call('recorder_stop_recording')
        recorded = await self.position(name, 0)
        with as_module('tester'):
            self.kernel.tools.kernel_delete_tool_atomic('direct_mail')
        self.assertEqual(self.targets(self.root, (child,), tool='direct_mail'), [])
        self.assertEqual(self.targets(self.root, (child,), tool='direct_mail', world=recorded),
                         {'status': 'ok', 'targets': [child]})
        self.assertEqual(self.targets(child, (self.root,), tool='address_mail', world=recorded),
                         {'status': 'ok', 'targets': []})
