# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Простой, завершение прозой и ожидания на живом стенде."""
import os
from dataclasses import replace
from importlib import import_module

from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.activity import AgentActivityParams
from kernel.modules.model import FUNCTION_ASYNC
from tests._support import world
from tests._support.module_packages import load_modules
from tests._support.settings import current_settings_path
from tests.base import ROOT
from tests.e2e.recognizer.scenario_traces import TABLE, _module_set, right_text
from tests.stand.inference._support import InferenceStandCase, as_module

_COPIED = set()
WAIT_RIGHT = ('tool: wait_agent\narguments:\n  target_activity_id:\n    constraint: |\n'
              '      assert: const.true\n')


class _IdleGuardStand(InferenceStandCase):
    SCRIPT = ([{'content': 'resumed'}],)
    IDLE_SETTINGS = '[scan]\nperiod_sec = 1\n[timeout]\nfixed_first_sec = 30\n'

    def load_modules(self):
        folder = _module_set()
        if folder not in _COPIED:
            source = os.path.join(ROOT, 'modules', 'idle_guard')
            destination = os.path.join(folder, 'idle_guard')
            world.copy_tree(source, destination, ignore=world.ignore_patterns('__pycache__'))
            _COPIED.add(folder)
        path = current_settings_path(self.settings_dir, 'idle_guard')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, self.IDLE_SETTINGS)
        load_modules(self.kernel, folder, {**TABLE, 'idle_guard': {'critical': True}})

    def _forward_stub(self, payload):
        return None

    def wait_agent(self, agent, target):
        self.add(agent, WAIT_RIGHT, author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))
        self.add(agent, 'tool: wait_agent\ntarget_activity_id: ' + target.value, author=agent)

    def announcements(self, agent):
        return [message for message in self.feed(agent) if 'Confirmed circular wait' in self.text_of(message)]


class IdleGuardStandTest(_IdleGuardStand):
    async def test_public_settings_functions_and_clean_unload(self):
        agent = self.agent()
        modules = self.kernel.modules
        self.assertTrue(modules.kernel_module_exists_atomic('idle_guard'))
        infos = modules.kernel_get_module_public_functions_atomic('idle_guard')
        self.assertEqual({info.name: info.function_class for info in infos}, {
            'gui_activity_settings_get': FUNCTION_ASYNC,
            'gui_activity_setting_get': FUNCTION_ASYNC,
            'gui_activity_settings_set': FUNCTION_ASYNC,
        })
        with as_module('tester'):
            result = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_settings_set', agent, 'guard', {'inactivity_expected': True}, (), None)
            self.assertEqual(result, {'inactivity_expected': None})
            setting = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_setting_get', agent, 'guard', 'inactivity_expected', None)
            self.assertEqual(setting, {'value': True})
            settings = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_settings_get', agent, 'guard', None)
            self.assertEqual(settings['policy']['value'], 'default')
        await self.kernel.kernel_shutdown_async(0)
        self.assertFalse(modules.kernel_module_exists_atomic('idle_guard'))
        for code in ('modules.registration_auto_removed', 'modules.journal_gap'):
            self.assertFalse([item for item in self.notifications(self.kernel, code=code)
                              if any(frame.module == 'idle_guard' for frame in item.context)])

    async def test_confirmed_wait_cycle_wakes_agent_via_regular_slot(self):
        first, second = self.agent(), self.agent()
        for agent, target in ((first, second), (second, first)):
            self.wait_agent(agent, target)
        self.assertTrue(await self.wait_for(lambda: self.announcements(first) or self.announcements(second), 5))
        self.assertTrue(await self.wait_for(
            lambda: any('the wait was interrupted' in self.text_of(message)
                        for agent in (first, second) for message in self.feed(agent)), 5))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(first))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(second))
        for agent in (first, second):
            if self.announcements(agent):
                await self.settle(agent)

    async def test_single_live_wait_is_preserved(self):
        first, second = self.agent(), self.agent()
        self.wait_agent(first, second)

        def pending():
            return next((message for message in self.feed(first)
                         if self.meta_of(message).get('answer') is True and not message.chunks), None)

        self.assertTrue(await self.wait_for(pending, 5))
        # Больше одного такта самого сканера. Отсутствие сообщения проверяется при работающем настоящем туле.
        await self.quiet(2.0)
        self.assertIsNotNone(pending())
        self.assertFalse(self.announcements(first))
        self.assert_no_warnings(self.kernel)

    async def test_paused_snapshot_cycle_is_rebuilt_and_notified_on_resume(self):
        first, second = self.agent(), self.agent()
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        try:
            for agent, target in ((first, second), (second, first)):
                self.wait_agent(agent, target)
            frame = self.snapshot_i(self.kernel)
            await self.load_world(self.kernel, frame)
            await self.quiet(1.25)
            self.assertFalse(self.announcements(first) or self.announcements(second))
        finally:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: self.announcements(first) or self.announcements(second), 6),
                        (self.dump(first), self.dump(second)))
        for agent in (first, second):
            if self.announcements(agent):
                await self.settle(agent)

    async def test_opt_in_policy_stops_youngest_only_after_a_new_confirmed_cycle(self):
        first = self.agent()
        second = self.agent(meta=((AREA_GLOBAL, 'idle_guard.policy', 'stop'),))
        for agent, target in ((first, second), (second, first)):
            self.wait_agent(agent, target)
        self.assertTrue(await self.wait_for(lambda: self.announcements(second), 6))
        await self.settle(second)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(second))
        self.wait_agent(second, first)
        self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(second), 6))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(first))
        await self.settle(first)


class ConversationalCycleTest(_IdleGuardStand):
    SCRIPT = ([{'content': 'WAIT ALL: bob'}], [{'content': 'WAIT ALL: alice'}], [{'content': 'resumed'}])

    async def test_completed_answers_to_guard_questions_form_a_cycle(self):
        with as_module('tester'):
            alice = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(id_tail='alice'))
            bob = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(id_tail='bob'))
        self.add(alice, 'I am waiting for Bob.', author=alice)
        self.add(bob, 'I am waiting for Alice.', author=bob)
        self.assertTrue(await self.wait_for(lambda: self.announcements(alice) or self.announcements(bob), 40),
                        (self.dump(alice), self.dump(bob), tuple(self.requests)))
        for agent in (alice, bob):
            replies = [message for message in self.feed(agent) if self.text_of(message).startswith('WAIT ALL:')]
            self.assertTrue(replies)
            self.assertTrue(self.meta_of(replies[0]).get('no_forward'))
        await self.quiet()


class SilentFinishTest(_IdleGuardStand):
    async def test_finished_prose_gets_a_finish_task_reminder(self):
        agent = self.agent()
        self.add(agent, 'Task is complete. The result is ready.', author=agent)

        def reminder():
            return any('call finish_task with the result' in self.text_of(message)
                       and self.meta_of(message).get('inference.from') == 'idle_guard' for message in self.feed(agent))

        self.assertTrue(await self.wait_for(reminder, 40), self.dump(agent))
        await self.settle(agent, answers=1)


class StructuredFinishTest(_IdleGuardStand):
    ANSWER = 'Проверил каждую строку.'
    SCRIPT = ([{'content': f'tool: finish_task\nanswer: {ANSWER}'}],)

    async def test_report_gets_finish_reminder_and_reaches_parent(self):
        parent = self.acts.kernel_find_activity_atomic(self.root)
        agent = self.agent()
        self.add(agent, right_text('finish_task'), author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))
        self.add(agent, f'## Status\ndone\n\n## Result\n{self.ANSWER}', author=agent)

        with as_module('tester'), parent.meta.scope(AREA_GLOBAL, 'inference.disable'):
            self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(agent), 40))
            self.assertIn('call finish_task with the result', self.request(0)['messages'][-1]['content'])
            self.assertIn(self.ANSWER, [self.text_of(message) for message in self.feed(self.root)])
        self.assert_no_warnings(self.kernel)

    async def test_diagnoses_use_report_header_and_whole_wait_words(self):
        state = import_module('modules.idle_guard.state')
        observe = import_module('modules.idle_guard.observe')
        scanner = import_module('modules.idle_guard.scanner')
        agent = self.agent()
        await self.quiet()  # Дать инференсу обработать рождение агента с пустой лентой.
        activity = self.acts.kernel_find_activity_atomic(agent)
        default = state.POLICIES['default']
        cases = (
            ('\n  ## STATUS\n\n  Done  \n\n## Result\nЯ жду результата.', 'SILENT_FINISH'),
            (self.ANSWER, 'UNKNOWN_IDLE'),
            ('Я ЖДУ, пока придёт ответ.', 'WAITING'),
            ('Ожидаю.', 'WAITING'),
            ('Жду2, жду_ответ, дожду, предожидаю', 'UNKNOWN_IDLE'),
            ('I am waiting for the result.', 'WAITING'),
            ('Мы ожидаем ответа.', 'WAITING'),
            ('等待回复。', 'WAITING'),
            ('## Status\npartial', 'UNKNOWN_IDLE'),
            ('## Status\nblocked', 'UNKNOWN_IDLE'),
            ('## Status\nfailed', 'UNKNOWN_IDLE'),
            ('> ## Status\n> done', 'UNKNOWN_IDLE'),
            ('Проверка отчёта\n\n## Status\ndone', 'UNKNOWN_IDLE'),
        )
        with as_module('tester'), activity.meta.scope(AREA_GLOBAL, 'inference.disable'):
            for content, diagnosis in cases:
                with self.subTest(content=content):
                    turn = self.add(agent, content, author=agent)
                    record = scanner.Agent(self.room_id, None, last_turn=turn)
                    self.assertEqual(observe.classify(state.CTX, activity, record, default)[0], diagnosis)
                    if diagnosis == 'WAITING':
                        chosen = replace(default, allow_wait=True)
                        self.assertEqual(observe.classify(state.CTX, activity, record, chosen)[0], 'INSTRUCTED_WAIT')
            tracker = scanner.Tracker(state.CTX, state.SETTINGS)
            previous = self.add(agent, 'Проверяю строки.', author=agent)
            current = self.add(agent, self.ANSWER, author=agent)
            self.assertTrue(tracker.new_progress(agent, current, previous))
        self.assert_no_warnings(self.kernel)


class IdleGuardThresholdTest(_IdleGuardStand):
    IDLE_SETTINGS = '[timeout]\nfixed_first_sec = 600\n'

    async def test_threshold_uses_shipped_default_override_and_adaptive_samples(self):
        schema = import_module('modules.idle_guard.schema')
        policy = import_module('modules.idle_guard.policy')
        state = import_module('modules.idle_guard.state')
        with as_module('tester'):
            shipped = await self.kernel.modules.kernel_read_default_settings_async('idle_guard')
        self.assertEqual(shipped.get('timeout.fixed_first_sec'), 300)
        self.assertEqual(shipped.node('timeout.fixed_first_sec').markup['default'], 300)
        self.assertEqual(schema.Timeout().fixed_first_sec, 300)
        self.assertEqual(state.SETTINGS.timeout.fixed_first_sec, 600)

        chosen = state.POLICIES['default']
        samples = (80, 100, 120, 140)
        for mode in ('fixed', 'auto', 'adaptive'):
            for config, fallback in ((schema.Settings(), 300), (state.SETTINGS, 600)):
                with self.subTest(mode=mode, fallback=fallback):
                    settings = replace(config, timeout=replace(config.timeout, mode=mode))
                    for count in range(4):
                        self.assertEqual(policy.threshold(settings, chosen, samples[:count]), fallback)
                    self.assertEqual(policy.threshold(settings, chosen, samples), fallback if mode == 'fixed' else 330)
