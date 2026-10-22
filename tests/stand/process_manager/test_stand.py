# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля менеджмента процессов: регистрации по канону, перечни, снятие своих и отказ на чужих, ветка, устаревшая
ручка, настройка, утверждение, снимки, всё — актами (ТЗ модуля §6)."""
import sys
import unittest

from kernel.acts.model import ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER, ATOMIC_ACT_RUN_AFTER, KIND_ATOMIC
from kernel.rules import CheckContext
from tests.stand.process_manager._support import MODULE, ProcessStandCase

TOOLS = {'list_my_processes', 'list_processes', 'kill_my_process', 'kill_process', 'kill_my_process_tree',
         'kill_process_tree', 'set_priority', 'set_affinity'}
ACTING = TOOLS - {'list_my_processes', 'list_processes'}
ACTS = {'sys.process.parent'}
#: Акты ядра, которыми модуль снимает и настраивает процесс по ручке (вместо своих прежних `sys.process.*`).
KERNEL_ACTS = ('proc.terminate', 'proc.priority', 'proc.affinity')
LINUX = sys.platform.startswith('linux')


async def _terminate_without_soft(pid, start_token, hard=False, *, original):
    """Затенение `proc.terminate_async` как на Windows: мягкого сигнала чужому процессу нет — отказ ядра «платформа
    не умеет»; жёсткий — тело ядра."""
    from kernel.acts.errors import ActRefusedRuntimeError
    if not hard:
        raise ActRefusedRuntimeError('proc.terminate: платформа не умеет — мягкое снятие')
    return await original(pid, start_token, hard)


async def _affinity_unsupported(pid, start_token, cpus, *, original):
    """Затенение `proc.affinity_async` как на macOS: привязки к ядрам нет — отказ ядра «платформа не умеет»."""
    from kernel.acts.errors import ActRefusedRuntimeError
    raise ActRefusedRuntimeError('proc.affinity: платформа не умеет — привязки к ядрам нет')
FOREIGN = 1     # init: не потомок процесса тестов


class RegistrationsTest(ProcessStandCase):
    async def test_registrations_follow_the_canon(self):
        tools = {t.name: t for t in self.kernel.tools.kernel_get_tools_atomic() if t.owner == MODULE}
        self.assertEqual(set(tools), TOOLS)
        for tool in tools.values():
            meta = dict(tool.meta)
            self.assertTrue(tool.external, tool.name)
            self.assertFalse(tool.required, tool.name)
            self.assertEqual(tool.group, 'process_control', tool.name)
            self.assertEqual(tool.default_timeout, 120, tool.name)
            self.assertIs(meta.get('only_direct_resolution'), True, tool.name)
            self.assertEqual(meta.get('auto_import_mark'), ('process',), tool.name)
            self.assertEqual(meta.get('auto_export_mark'), ('process',) if tool.name in ACTING else None, tool.name)
        for name in ACTS:
            act = self.act(name)
            self.assertEqual(act.kind, KIND_ATOMIC, name)
            self.assertIn('process', act.categories, name)
            self.assertNotIn('irreversible', act.categories, name)
            self.assertEqual(self.act(name).owner, MODULE, name)
        for name in KERNEL_ACTS:
            self.assertNotEqual(self.act(name).owner, MODULE, f'{name}: акт ядра, модуль его не затеняет')
        assertions = [a for a in self.kernel.rules.kernel_get_assertions_atomic() if a.owner == MODULE]
        self.assertEqual([(a.name, a.sync_allowed) for a in assertions], [('process.belongs_to_our_tree', True)])
        self.assert_no_warnings(self.kernel)

    async def test_who_it_acts_on_stays_outside_detail_blocks(self):
        """На кого действует тул — суть, не ужимается ни на каком уровне (арх §7)."""
        for name, phrase in (('kill_my_process', 'started by the agent system'), ('kill_process', 'any one process'),
                             ('kill_my_process_tree', 'all its descendants'), ('kill_process_tree', 'all its descendants')):
            description = self.kernel.tools.kernel_get_tool_info_atomic(name).description['en']
            self.assertIn(phrase, description.split('{{#lod}}')[0], name)

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_settings_defaults_apply_and_out_of_range_is_refused(self):
        from kernel.lib.validation import validate
        from modules.process_manager import schema
        settings = self.module_state.SETTINGS
        self.assertEqual((settings.list.max_rows, settings.list.include_command_line, settings.kill.grace_seconds),
                         (200, False, 3.0))
        for broken in ({'list': {'max_rows': 5}}, {'kill': {'grace_seconds': 61}}, {'list': {'rows': 10}}):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                validate(broken, schema.ProcessManagerSettings, where='settings.toml')


class ListingTest(ProcessStandCase):
    async def test_my_list_sees_own_child_and_not_init(self):
        pid = await self.spawn()
        answer = await self.call('list_my_processes')
        self.assertIn(self.handle(pid), answer)
        self.assertNotIn(f'\n{self.handle(FOREIGN)} ', answer)

    async def test_full_list_sees_init(self):
        answer = await self.call('list_processes')
        self.assertIn(self.handle(FOREIGN), answer)
        self.assert_no_warnings(self.kernel)

    async def test_row_ceiling_cuts_with_note_and_info(self):
        self.module_state.SETTINGS.list.max_rows = 10
        answer = await self.call('list_processes')
        self.assertIn('the list is cut at the row ceiling', answer)
        self.assertEqual(len(self.notifications(self.kernel, 'process_manager.list_truncated')), 1)

    async def test_command_lines_only_by_setting(self):
        pid = await self.spawn()
        self.assertNotIn('time.sleep', await self.call('list_my_processes'))
        self.module_state.SETTINGS.list.include_command_line = True
        if LINUX:
            self.assertIn('time.sleep', await self.call('list_my_processes'))
        self.assertTrue(self.alive(pid, self.token(pid)))


class KillTest(ProcessStandCase):
    async def test_kill_my_process_refuses_foreign_and_warns(self):
        token = self.token(FOREIGN)
        answer = await self.call('kill_my_process', process=self.handle(FOREIGN))
        self.assertIn('works only with its own processes', answer)
        self.assertTrue(self.alive(FOREIGN, token))
        self.assertEqual(len(self.notifications(self.kernel, 'process_manager.kill_outside_tree')), 1)

    async def test_kill_my_process_refuses_the_system_itself(self):
        answer = await self.call('kill_my_process', process=self.handle(self.system_pid()))
        self.assertIn('agent system process itself', answer)

    async def test_soft_signal_kills_an_obedient_child(self):
        pid = await self.spawn()
        token = self.token(pid)
        answer = await self.call('kill_my_process', process=f'{pid}:{token}')
        self.assertIn('exited on the soft signal', answer)
        self.assertFalse(self.alive(pid, token))
        self.assert_no_warnings(self.kernel)

    async def test_platform_without_soft_signal_kills_hard_with_a_note(self):
        """Мягкого снятия у платформы нет (Windows) — процесс снимается жёстко сразу, агенту — пометка, оператору —
        тишина: это ответ платформы, не сбой."""
        from tests._support.frames import as_module
        with as_module('windows-like'):
            self.kernel.acts.kernel_shadow_act_atomic('proc.terminate_async', _terminate_without_soft)
        pid = await self.spawn()
        token = self.token(pid)
        answer = await self.call('kill_my_process', process=f'{pid}:{token}')
        self.assertIn('no way to end the process softly', answer)
        self.assertFalse(self.alive(pid, token))
        self.assert_no_warnings(self.kernel)

    async def test_stubborn_child_is_killed_hard_after_grace(self):
        self.module_state.SETTINGS.kill.grace_seconds = 0.3
        pid = await self.spawn('stubborn')
        await self.ignoring_soft_signal(pid)
        token = self.token(pid)
        answer = await self.call('kill_process', process=f'{pid}:{token}')
        self.assertIn('killed hard', answer)
        self.assertFalse(self.alive(pid, token))

    async def test_zero_grace_kills_hard_at_once(self):
        self.module_state.SETTINGS.kill.grace_seconds = 0
        pid = await self.spawn('stubborn')
        await self.ignoring_soft_signal(pid)
        token = self.token(pid)
        self.assertIn('killed', await self.call('kill_my_process', process=f'{pid}:{token}'))
        self.assertFalse(self.alive(pid, token))

    async def test_tree_is_killed_with_descendants(self):
        self.module_state.SETTINGS.kill.grace_seconds = 0.5
        pid = await self.spawn('spawn', '2')
        marker_holders = []

        def grandchildren():
            marker_holders[:] = [child for child in self.find('grandchild', parent=pid)]
            return len(marker_holders) == 2
        self.assertTrue(await self.wait_for(grandchildren, 10))
        members = [(member, self.token(member)) for member in marker_holders + [pid]]
        answer = await self.call('kill_my_process_tree', process=self.handle(pid))
        self.assertIn('killed 3', answer)
        for member in members:
            self.assertFalse(self.alive(*member), member)

    async def test_single_kill_leaves_descendants(self):
        self.module_state.SETTINGS.kill.grace_seconds = 0.5
        pid = await self.spawn('spawn', '1')
        found = []
        self.assertTrue(await self.wait_for(lambda: bool(found.extend(self.find('grandchild', parent=pid)) or found), 10))
        grandchild = (found[0], self.token(found[0]))
        await self.call('kill_my_process', process=self.handle(pid))
        self.assertTrue(self.alive(*grandchild), 'потомки одиночным снятием не снимаются (арх II.4.2)')

    async def test_stale_handle_is_an_ordinary_answer(self):
        pid = await self.spawn()
        token = self.token(pid)
        answer = await self.call('kill_process', process=f'{pid}:{token + 1}')
        self.assertIn('handle is stale', answer)
        self.assertTrue(self.alive(pid, token), 'по устаревшей ручке ничего не снято')

    async def test_bad_handle_is_refused_with_format_hint(self):
        self.assertIn('number:token', await self.call('kill_process', process='12345'))

    async def test_every_os_call_goes_through_acts(self):
        seen = []
        for event in (ACT_RUN_AFTER, ATOMIC_ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER):
            self.subscribe(self.kernel, event, lambda payload: seen.append(payload.act), module='act-watcher')
        pid = await self.spawn()
        await self.call('kill_my_process', process=self.handle(pid))
        for name in ('proc.terminate_async', 'sys.process.parent', 'sys.process.start_token', 'sys.process.alive'):
            self.assertIn(name, seen)


class TuningTest(ProcessStandCase):
    async def test_platform_without_affinity_answers_plainly(self):
        from tests._support.frames import as_module
        with as_module('mac-like'):
            self.kernel.acts.kernel_shadow_act_atomic('proc.affinity_async', _affinity_unsupported)
        pid = await self.spawn()
        answer = await self.call('set_affinity', process=self.handle(pid), cores='0')
        self.assertIn('not done: the operating system cannot do this', answer)
        self.assert_no_warnings(self.kernel)

    async def test_priority_named_levels(self):
        pid = await self.spawn()
        self.assertIn('below_normal', await self.call('set_priority', process=self.handle(pid), priority='below_normal'))
        self.assertIn('no priority level', await self.call('set_priority', process=self.handle(pid), priority='turbo'))
        self.assert_no_warnings(self.kernel)

    @unittest.skipUnless(LINUX, 'привязка к ядрам проверяется там, где её даёт ОС')
    async def test_affinity_and_bad_cores(self):
        pid = await self.spawn()
        self.assertIn('bound to cores 0', await self.call('set_affinity', process=self.handle(pid), cores='0'))
        self.assertIn('comma-separated numbers', await self.call('set_affinity', process=self.handle(pid), cores='x'))
        self.assertIn('comma-separated numbers', await self.call('set_affinity', process=self.handle(pid), cores='100000'))


class AssertionTest(ProcessStandCase):
    def check(self, argument):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'process.belongs_to_our_tree'}, format='structure', strict=True)
        return tree.check(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_own_child_true_foreign_and_garbage_reasons(self):
        pid = await self.spawn()
        self.assertIs(self.check(self.handle(pid)), True)
        self.assertIn('not started by the agent system', str(self.check(self.handle(FOREIGN))))
        self.assertIn('not a process handle', str(self.check('nonsense')))
        self.assertIsNot(self.check(f'{pid}:{self.token(pid) + 1}'), True, 'устаревшая ручка — не наш процесс')


class SnapshotTest(ProcessStandCase):
    async def test_listing_restarts_and_actions_abort(self):
        from modules.process_manager import snapshot

        class Record:
            def __init__(self, name, arguments):
                self.tool_name, self.arguments = name, arguments
        ctx = self.module_state.CTX
        abort = self.module.restore_tool_state(ctx, Record('kill_process', (('process', '1:1'),)), None, (), None)
        self.assertIn('could hit a foreign process', await abort())
        restart = self.module.restore_tool_state(ctx, Record('list_my_processes', ()), None, (), None)
        self.assertIn('agent system processes', await restart())
        self.assertEqual(snapshot.ABORT, frozenset(ACTING))
        self.assertIsNone(self.module.get_i_state(ctx, None, ()))


if __name__ == '__main__':
    unittest.main()
