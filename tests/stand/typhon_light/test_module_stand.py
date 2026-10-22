# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд TyphonLight: загрузка и выгрузка, регистрации по канону, дверь хоста, процессы только актами (ТЗ §13 п.1, 2,
11)."""
import unittest

from kernel.modules.model import FUNCTION_ASYNC
from tests._support.processes import process_alive
from tests.stand.typhon_light._support import ACT_EVENTS, MODULE, TyphonStandCase

TOOLS = {'calculate', 're_fullmatch', 're_search', 're_extract_groups', 're_sub', 're_split', 're_validate_extract',
         're_finditer', 're_filter_lines', 're_transform_format', 're_multipattern_search', 're_check_syntax'}
PUBLIC = {'typhon_regex_fullmatch', 'typhon_regex_match', 'typhon_regex_search', 'typhon_regex_findall',
          'typhon_regex_finditer', 'typhon_regex_sub', 'typhon_regex_subn', 'typhon_regex_split', 'typhon_regex_escape'}
EFFECTORS = {'analyzer_any_typhon_code', 'analyzer_any_typhon_expression', 'processor_any_typhon_code',
             'processor_any_typhon_expression', 'analyzer_text_regex_count', 'processor_text_regex_sub',
             'processor_text_regex_split', 'processor_text_regex_filter_lines'}
PROCESS_ACTS = ('proc.spawn', 'stdio.write', 'stdio.read.begin', 'stdio.read.next')


class RegistrationsTest(TyphonStandCase):
    async def test_registrations_follow_the_canon(self):
        tools = {t.name: t for t in self.kernel.tools.kernel_get_tools_atomic() if t.owner == MODULE}
        self.assertEqual(set(tools), TOOLS)
        for tool in tools.values():
            self.assertTrue(tool.external, tool.name)
            self.assertFalse(tool.required, tool.name)
            self.assertEqual(tool.default_timeout, 300, tool.name)
            self.assertEqual(tool.group, 'python' if tool.name == 'calculate' else 'regex', tool.name)
            self.assertEqual(dict(tool.meta).get('auto_export_mark'), [], tool.name)
            self.assertNotIn('only_direct_resolution', dict(tool.meta), tool.name)
            self.assertIn('ru', tool.description)
            self.assertIn('en', tool.description)
        assertions = [a for a in self.kernel.rules.kernel_get_assertions_atomic() if a.owner == MODULE]
        self.assertEqual(len(assertions), 21)
        self.assertTrue(all(a.name.startswith('typhon.') and not a.sync_allowed for a in assertions))
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, PUBLIC)
        self.assertTrue(all(f.function_class == FUNCTION_ASYNC for f in functions))
        effectors = {e.name for e in self.kernel.multimodal.kernel_get_effectors_atomic() if e.owner == MODULE}
        self.assertEqual(effectors, EFFECTORS)
        self.assert_no_warnings(self.kernel)

    async def test_no_mechanism_words_in_names_or_arguments(self):
        """Запас защиты задаётся настройками модуля; в именах и аргументах тулов и утверждений его нет (агент их видит)."""
        words = ('budget', 'serotonin', 'cortisol', 'limit', 'allowance')
        names = []
        for tool in self.kernel.tools.kernel_get_tools_atomic():
            if tool.owner == MODULE:
                names += [tool.name] + [argument.name for argument in tool.arguments]
        for assertion in self.kernel.rules.kernel_get_assertions_atomic():
            if assertion.owner == MODULE:
                names += [assertion.name] + [parameter.name for parameter in assertion.schema]
        leaked = [name for name in names if any(word in name.casefold() for word in words)]
        self.assertEqual(leaked, [])

    async def test_host_door_is_set_by_init(self):
        self.assertIs(self.lib.get_host(), self.module_state.HOST)
        self.assertEqual(type(self.module_state.HOST).__name__, 'ActsHost')

    async def test_calculate_description_has_three_detail_levels_and_language_prompt(self):
        description = self.kernel.tools.kernel_get_tool_info_atomic('calculate').description['en']
        self.assertEqual(description.count('{{#lod}}'), 1)
        self.assertEqual(description.count('{{#or}}'), 2)
        self.assertIn(self.lib.get_language_prompt(), description)
        head = description.split('{{#lod}}')[0]
        self.assertIn('Everything is forbidden except', head, 'критичное для корректности — вне блоков')
        self.assertNotIn('CPython', head, 'контур виртуальной реальности: «настоящий/не настоящий» агенту не говорят')


class ProcessesThroughActsTest(TyphonStandCase):
    async def test_every_worker_process_goes_through_acts(self):
        seen = []
        for event in ACT_EVENTS:
            self.subscribe(self.kernel, event, lambda payload: seen.append((payload.act, payload.caller)),
                           module='act-watcher')
        answer = await self.answer('calculate', expression='6 * 7')
        self.assertEqual(answer.chunks[0].text, '42')
        names = [name for name, _ in seen]
        for act in PROCESS_ACTS:
            self.assertIn(act, names)
        self.assertEqual(names.count('proc.spawn'), 1, 'один воркер на один прогон с пустым пулом')

    async def test_unload_closes_the_pool(self):
        spawned = []
        self.subscribe(self.kernel, 'act_run_after_non_atomic',
                       lambda payload: spawned.append(payload.result) if payload.act == 'proc.spawn' else None,
                       module='spawn-watcher')
        await self.answer('re_search', pattern='b+', text='abbbc')
        self.assertEqual(len(spawned), 1)
        await self.close_pool()
        ok = await self.wait_for(lambda: not process_alive(spawned[0].pid, kernel=self.kernel))
        self.assertTrue(ok, 'после закрытия пула воркер жив')
        self.assert_no_warnings(self.kernel)


class UnloadTest(TyphonStandCase):
    async def test_unload_closes_pool_and_leaves_no_registrations(self):
        spawned = []
        self.subscribe(self.kernel, 'act_run_after_non_atomic',
                       lambda payload: spawned.append(payload.result) if payload.act == 'proc.spawn' else None,
                       module='spawn-watcher')
        await self.answer('calculate', expression='1')
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.unload_failed'), ())
        self.assertTrue(await self.wait_for(lambda: not process_alive(spawned[0].pid)), 'после выгрузки воркер жив')


if __name__ == '__main__':
    unittest.main()
