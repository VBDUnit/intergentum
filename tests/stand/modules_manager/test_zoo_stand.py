# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Зоопарк модулей на живом ядре (вердикт к отчёту 1.13: «затести качественно»).

Набор `tests/_dummies/modules_manager/zoo/` копируется во временную папку один раз на класс (пакет `modules.<имя>`
в процессе один — ТЗ §2.6), чтобы повредить файл под хешем, не трогая фикстуры репозитория. Три модуля: аккуратный
`zoo_acts` (акт, тень акта ядра, тип события и подписка, публичные функции, глобальная переменная — снимает всё сам),
ленивый `zoo_tools` (тулы, утверждение, эффектор, публичные функции — не снимает ничего; требует `zoo_acts`) и
хрупкий `zoo_fragile` (`init` падает — ось критичности).
"""
import asyncio
import os
import shutil
import tempfile

from kernel.acts.errors import ActNotAllowedError
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import MetaAccessError
from kernel.globals.errors import GlobalVariableAccessError
from kernel.modules import STATE_FAILED, STATE_LOADED, STATE_UNLOADED, ModuleLoadError, ModuleUnloadingError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.tools.model import OUTCOME_ERROR, OUTCOME_RESULT
from tests._support.module_packages import load_modules
from tests.contract.kernel.modules_manager._support import module_state, set_dir
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase, as_module
from tests.contract.sync._support import DEADLINE
from tools import module_hash as hash_tool

ACTS, TOOLS, FRAGILE = 'zoo_acts', 'zoo_tools', 'zoo_fragile'
#: Что ленивый модуль оставляет ядру: вид журнала → ключ (ТЗ §1 п.9, предупреждение по каждой регистрации).
LAZY_LEFTOVERS = {('tools', 'zoo_double_host'), ('tools', 'zoo_blind'), ('assertions', 'zoo.is_even'),
                  ('effectors', 'analyzer_zoo_length'), ('public_functions', 'steal_semilocal'),
                  ('public_functions', 'peek'), ('public_functions', 'write_own_local'),
                  ('public_functions', 'touch_kernel_global')}


class ZooStandTest(ToolsAsyncContractCase):
    folder = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.folder = tempfile.mkdtemp(prefix='modules-zoo-')
        cls.addClassCleanup(lambda: shutil.rmtree(cls.folder, ignore_errors=True))
        shutil.copytree(set_dir('zoo'), cls.folder, dirs_exist_ok=True)

    def _kernel(self, **overrides):
        overrides.setdefault('kernel_language', 'en')
        overrides.setdefault('strict_errors', False)   # хрупкий модуль зоопарка падает в init нарочно: обычный режим
        return self.make_tools_kernel(**overrides)

    def _load(self, kernel, table=None):
        return load_modules(kernel, self.folder, table if table is not None else {})

    @staticmethod
    def _state(kernel, name):
        return kernel.modules.kernel_get_module_info_atomic(name).state

    async def _shutdown(self, kernel):
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    # --- загрузка: порядок, критичность, хрупкий ---

    async def test_load_order_and_fragile_is_reported(self):
        kernel = self._kernel()
        report = self._load(kernel)
        self.assertEqual(report.loaded, (ACTS, TOOLS), 'зависимость раньше зависимого')
        self.assertEqual(set(report.failed), {FRAGILE})
        self.assertIn('хрупкий', report.failed[FRAGILE])
        self.assertEqual(self._state(kernel, FRAGILE), STATE_FAILED)
        self.assertEqual(len([n for n in self.notifications(kernel, 'errors.reported', SEVERITY_ERROR)
                              if n.payload['kind'] == 'module_init_error']), 1)
        self.assertFalse(kernel.modules.kernel_module_exists_atomic(FRAGILE))
        await self._shutdown(kernel)
        self.assert_no_warnings(kernel, allowed=('modules.registration_auto_removed', 'errors.reported'))

    async def test_critical_fragile_kills_the_load(self):
        kernel = self._kernel()
        with self.assertRaises(ModuleLoadError) as caught:
            self._load(kernel, {FRAGILE: {'critical': True}})
        self.assertIn(FRAGILE, str(caught.exception))
        await self._shutdown(kernel)

    async def test_critical_flag_is_visible_and_events_know_it(self):
        kernel = self._kernel()
        self._load(kernel, {ACTS: {'critical': True}})
        self.assertTrue(kernel.modules.kernel_get_module_info_atomic(ACTS).critical)
        self.assertFalse(kernel.modules.kernel_get_module_info_atomic(TOOLS).critical)
        subs = kernel.events.kernel_get_subscriptions_atomic('zoo_acts_pulse_atomic')
        self.assertEqual([(s.owner, s.critical) for s in subs], [(ACTS, True)])
        await self._shutdown(kernel)

    # --- акты, тень, события, глобальные ---

    async def test_act_shadow_event_and_global_live_and_die_with_the_module(self):
        kernel = self._kernel()
        self._load(kernel)
        acts = kernel.acts
        self.assertEqual(acts.kernel_get_act_atomic('zoo.acts.double').run('21').value, 42)
        self.assertEqual(acts.kernel_get_act_atomic('zoo.acts.double').owner, ACTS)
        host = acts.kernel_get_act_atomic('sys.hostname')
        self.assertTrue(host.is_shadowed)
        self.assertEqual(host.owner, ACTS)
        self.assertTrue(host.run().value.startswith('zoo:'), 'тень зовёт оригинал и подписывает ответ')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('zoo_acts_loaded'), 1)
        self.assertTrue(kernel.events.kernel_event_kind_exists_atomic('zoo_acts_pulse_atomic'))
        with as_module('tester'):
            kernel.modules.kernel_call_module_function_atomic(ACTS, 'emit_pulse', 7)
            kernel.modules.kernel_call_module_function_atomic(ACTS, 'emit_pulse', 8)
        self.assertEqual(module_state(ACTS).PULSES, [7, 8], 'подписка модуля на свой тип работает')
        after = {}

        def on_unloaded(payload):
            # Снимок сразу после выгрузки модуля — до того, как завершение ядра снесёт и реестры ядра.
            if payload.module == ACTS:
                after['act'] = acts.kernel_act_exists_atomic('zoo.acts.double')
                after['shadowed'] = acts.kernel_get_act_atomic('sys.hostname').is_shadowed
                after['host'] = acts.kernel_get_act_atomic('sys.hostname').run().value
                after['kind'] = kernel.events.kernel_event_kind_exists_atomic('zoo_acts_pulse_atomic')
                after['global'] = kernel.globals.kernel_global_exists_atomic('zoo_acts_loaded')
            return None
        self.subscribe(kernel, 'module_unloaded_atomic', on_unloaded)
        await self._shutdown(kernel)
        self.assertTrue(module_state(ACTS).UNLOADED)
        self.assertEqual({key: value for key, value in after.items() if key != 'host'},
                         {'act': False, 'shadowed': False, 'kind': False, 'global': False})
        self.assertFalse(after['host'].startswith('zoo:'), 'расстенён: оригинал отвечает сам')
        self.assertEqual(self._state(kernel, ACTS), STATE_UNLOADED)
        self.assertEqual(self._state(kernel, TOOLS), STATE_UNLOADED)

    # --- тулы в комнате ---

    async def test_external_tool_calls_acts_and_blind_tool_is_refused(self):
        kernel = self._kernel()
        self._load(kernel)
        room_id, root_id = self.room(kernel)
        texts = {}
        self.subscribe(kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.tool_name, self.texts(kernel, p.activity_id)))
        payload = await self.run_tool(kernel, root_id, 'zoo_double_host', (('x', '5'),))
        self.assertEqual(payload.outcome, OUTCOME_RESULT)
        self.assertTrue(texts['zoo_double_host'][-1].startswith('10@zoo:'), texts['zoo_double_host'])
        payload = await self.run_tool(kernel, root_id, 'zoo_blind', (('x', '5'),))
        self.assertEqual(payload.outcome, OUTCOME_ERROR, 'не внешний тул актов не зовёт')
        self.assertIn(ActNotAllowedError.__name__, payload.error_text)
        self.assertEqual(kernel.tools.kernel_get_tool_info_atomic('zoo_double_host').owner, TOOLS)
        await self._shutdown(kernel)
        self.assertFalse(kernel.tools.kernel_tool_exists_atomic('zoo_double_host'))
        self.assertFalse(kernel.tools.kernel_tool_exists_atomic('zoo_blind'))

    # --- утверждение в дереве, эффектор ---

    async def test_assertion_and_effector_work_and_vanish(self):
        kernel = self._kernel()
        self._load(kernel)
        tree = kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': 'zoo.is_even'}, format='structure')
        self.assertIs(tree.check(4), True)
        self.assertIsNot(tree.check(3), True)
        self.assertIs(await kernel.rules.kernel_check_assertion_tree_async(tree, 10), True)
        effector = kernel.multimodal.kernel_find_effectors_atomic('analyzer_zoo_length')[0]
        self.assertEqual(effector.owner, TOOLS)
        ok, result = effector.try_invoke(TextChunk('abcd', type_hint='text/plain'))
        self.assertTrue(ok)
        self.assertEqual(result, {'length': 4})
        self.assertEqual(await effector.invoke_async(TextChunk('xy', type_hint='text/plain')), {'length': 2})
        await self._shutdown(kernel)
        self.assertFalse(kernel.rules.kernel_assertion_exists_atomic('zoo.is_even'))
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_zoo_length'))
        self.assertFalse(effector.can_run_async(), 'живой объект эффектора погашен')

    # --- мета: владелец и чужак; ядерные глобальные ---

    async def test_meta_ownership_between_modules(self):
        kernel = self._kernel()
        self._load(kernel)
        room_id, root_id = self.room(kernel)
        call = kernel.modules.kernel_call_module_function_atomic
        with as_module('tester'):
            call(ACTS, 'write_mark', root_id, 1)
            self.assertEqual(call(ACTS, 'read_marks', root_id), (1, 1))
            self.assertEqual(call(TOOLS, 'peek', root_id), (1, (False, None)),
                             'полулокальную читают все, локальная чужому не видна')
            with self.assertRaises(MetaAccessError):
                call(TOOLS, 'steal_semilocal', root_id, 2)
            call(TOOLS, 'write_own_local', root_id, 9)               # тот же ключ, своя локальная — не конфликт
            self.assertEqual(call(ACTS, 'read_marks', root_id), (1, 1), 'запись чужака владельца не задела')
            self.assertEqual(call(TOOLS, 'peek', root_id), (1, (True, 9)))
            with self.assertRaises(GlobalVariableAccessError):
                call(TOOLS, 'touch_kernel_global', 'kernel_zoo_probe', 1)
            with self.assertRaises(GlobalVariableAccessError):
                call(TOOLS, 'touch_kernel_global', 'Kernel_zoo_probe', 1)
            call(TOOLS, 'touch_kernel_global', 'zoo_tools_probe', 1)
        meta = kernel.activities.kernel_get_activity_meta_atomic(root_id)
        self.assertIn('*zoo_acts/zoo_acts.mark', [key.full for key in meta.keys()])
        await self._shutdown(kernel)

    # --- выгрузка: аккуратный молчит, ленивый — предупреждение по каждой регистрации ---

    async def test_tidy_module_is_silent_and_lazy_module_is_reported_per_registration(self):
        kernel = self._kernel()
        self._load(kernel)
        await self._shutdown(kernel)
        self.assertTrue(module_state(TOOLS).UNLOADED)
        auto = self.notifications(kernel, 'modules.registration_auto_removed', SEVERITY_WARNING)
        self.assertEqual({(n.payload.split('вида ')[1].split(' ')[0], n.payload.split('«')[2].split('»')[0])
                          for n in auto}, LAZY_LEFTOVERS)
        self.assertTrue(all(f'«{TOOLS}»' in n.payload for n in auto), 'все предупреждения — о ленивом')
        self.assertEqual(self.notifications(kernel, 'modules.journal_gap'), ())
        self.assert_no_warnings(kernel, allowed=('modules.registration_auto_removed', 'errors.reported'))
        self.assertEqual(kernel.modules.kernel_get_module_names_atomic(), ())
        self.assertEqual([t for t in kernel.tools.kernel_get_tools_atomic() if t.owner == TOOLS], [])
        self.assertEqual([a for a in kernel.acts.kernel_get_acts_atomic() if a.owner in (ACTS, TOOLS)], [])
        self.assertEqual([e for e in kernel.multimodal.kernel_get_effectors_atomic() if e.owner == TOOLS], [])
        self.assertEqual([k for k in kernel.events.kernel_get_event_kinds_atomic() if k.owner in (ACTS, TOOLS)], [])

    async def test_call_while_unloading_is_refused(self):
        kernel = self._kernel()
        self._load(kernel)
        seen = {}

        def on_unloading(payload):
            if payload.module == ACTS:
                try:
                    with as_module('tester'):
                        kernel.modules.kernel_call_module_function_atomic(ACTS, 'emit_pulse', 1)
                except ModuleUnloadingError as error:
                    seen['error'] = str(error)
                seen['exists'] = kernel.modules.kernel_module_exists_atomic(ACTS)
            return None
        self.subscribe(kernel, 'module_unloading_atomic', on_unloading)
        await self._shutdown(kernel)
        self.assertIn('выгружается', seen.get('error', ''))
        self.assertFalse(seen['exists'], 'выгружающийся — уже «нет»')

    # --- целостность: защитить хешем, потом повредить ---

    async def test_hash_protection_catches_corruption(self):
        folder = os.path.join(self.folder, ACTS)
        listing = hash_tool.compute(folder)
        kernel = self._kernel()
        report = self._load(kernel, {ACTS: {'files': listing}})
        self.assertIn(ACTS, report.loaded)
        self.assertTrue(kernel.modules.kernel_get_module_info_atomic(ACTS).hashed)
        await self._shutdown(kernel)
        target = os.path.join(folder, 'acts', 'double.py')
        with open(target, encoding='utf-8') as f:
            original = f.read()
        try:
            with open(target, 'a', encoding='utf-8') as f:
                f.write('\n# повреждение\n')
            kernel = self._kernel()
            report = self._load(kernel, {ACTS: {'files': listing}})
            self.assertEqual(report.loaded, (), 'зависимый от повреждённого тоже не грузится')
            self.assertEqual(self._state(kernel, ACTS), STATE_FAILED)
            self.assertEqual(self._state(kernel, TOOLS), STATE_FAILED)
            failed = self.notifications(kernel, 'modules.integrity_failed', SEVERITY_ERROR)
            self.assertEqual(len(failed), 1)
            self.assertIn('acts/double.py', failed[0].payload)
            self.assertEqual(len(self.notifications(kernel, 'modules.dependency_unmet', SEVERITY_ERROR)), 1)
            await self._shutdown(kernel)
            kernel = self._kernel()
            with self.assertRaises(ModuleLoadError):
                self._load(kernel, {ACTS: {'critical': True, 'files': listing}})
            await self._shutdown(kernel)
        finally:
            with open(target, 'w', encoding='utf-8') as f:
                f.write(original)
        kernel = self._kernel()
        self.assertEqual(self._load(kernel, {ACTS: {'files': listing}}).loaded, (ACTS, TOOLS), 'восстановлен')
        self.assertEqual(self._state(kernel, ACTS), STATE_LOADED)
        await self._shutdown(kernel)
