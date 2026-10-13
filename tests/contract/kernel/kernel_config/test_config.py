# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е-0 §3: изменение настроек ядра извне — одна ручка `kernel_config_async(**changes)`: класс каждой настройки
(`live` — сразу и в файл; `restart` — в файл, вступит после перезапуска; `fixed` — отказ с причиной), те же валидаторы,
что при старте, вето событием `config_changing_atomic`, запись `global_settings.toml` по месту актами с сохранением
комментариев, `kernel_config_pending_atomic`, встроенное ядро без файла — `pending` в памяти, двери контекста."""
import os
import tomllib

from kernel.acts import ACT_RUN_BEFORE, ASYNC_ACT_RUN_BEFORE
from kernel.config import (CONFIG_FIXED, CONFIG_LIVE, CONFIG_RESTART, CONFIG_CHANGED, CONFIG_CHANGING, ConfigOutcome,
                           KernelConfigError, config_class_of)
from kernel.events import FORM_SYNC, HandlerResult
from kernel.kernel import Kernel
from kernel.launch_config import LaunchConfiguration
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import KernelSettings
from sync.settings import DEBUG_MINIMAL, DEBUG_OFF
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state

SETTINGS_TEXT = '''# настройки ядра стенда
kernel_language = "ru"   # язык
debug = "minimal"
snapshot_facts_period = 5.0  # период фактов

[unrelated]
keep = 1992
'''


class _ConfigMixin:
    def settings_file(self, text=SETTINGS_TEXT):
        path = os.path.join(self.tmp_dir(), 'global_settings.toml')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def kernel_with_file(self, path, **overrides):
        overrides.setdefault('debug', DEBUG_MINIMAL)
        overrides.setdefault('kernel_language', 'ru')           # как в `SETTINGS_TEXT`: объект и файл — одно
        return self.make_modules_kernel(launch=LaunchConfiguration(settings_path=path), **overrides)

    @staticmethod
    def read(path):
        with open(path, 'rb') as f:
            return tomllib.load(f)


class ConfigClassesTest(_ConfigMixin, ModulesAsyncContractCase):
    def test_every_setting_has_a_class_and_the_defaults_are_as_decided(self):
        names = set(KernelSettings.__slots__)
        for name in names:
            self.assertIn(config_class_of(name), (CONFIG_LIVE, CONFIG_RESTART, CONFIG_FIXED), name)
        self.assertEqual(config_class_of('kernel_language'), CONFIG_RESTART)
        self.assertEqual(config_class_of('debug'), CONFIG_LIVE)
        for fixed in ('lock_quantum', 'notification_ring', 'act_max_objects', 'act_max_bytes', 'kernel_integrity_check',
                      'globals_segment', 'block_swap_dir'):
            self.assertEqual(config_class_of(fixed), CONFIG_FIXED, fixed)
        self.assertEqual(config_class_of('world_lock_grant_deadline'), CONFIG_RESTART)
        with self.assertRaises(KernelConfigError):
            config_class_of('no_such_setting_0905')

    async def test_restart_setting_is_written_but_not_applied_until_restart(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        outcome = await kernel.config.kernel_config_async(kernel_language='en')
        self.assertIsInstance(outcome, ConfigOutcome)
        self.assertEqual((outcome.applied, outcome.pending, outcome.refused, outcome.persisted),
                         ((), ('kernel_language',), (), True))
        self.assertEqual(kernel.settings.kernel_language, 'ru', 'живое значение — прежнее до перезапуска')
        self.assertEqual(kernel.config.kernel_config_pending_atomic(), {'kernel_language': 'en'})
        with open(path, encoding='utf-8') as f:
            text = f.read()
        line = next(line for line in text.splitlines() if line.startswith('kernel_language'))
        self.assertTrue(line.startswith('kernel_language = "en"') and line.endswith('# язык'), line)
        self.assertIn('# настройки ядра стенда', text)
        self.assertEqual(self.read(path)['unrelated']['keep'], 1992)
        info = self.notifications(kernel, 'config.changed', SEVERITY_INFO)
        self.assertEqual(len(info), 1)
        self.assertIn('kernel_language', str(info[0].payload))

    async def test_live_setting_is_applied_now_and_written(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        self.assertTrue(kernel.settings.guards_measure)
        outcome = await kernel.config.kernel_config_async(debug=DEBUG_OFF)
        self.assertEqual((outcome.applied, outcome.pending, outcome.persisted), (('debug',), (), True))
        self.assertEqual(kernel.settings.debug, DEBUG_OFF, 'живые настройки ядра сменились')
        self.assertFalse(kernel.settings.guards_measure)
        self.assertFalse(kernel.lock._measure, 'замок перечитал флаг сторожа — крючок применения')
        self.assertFalse(kernel.acts._measure, 'менеджер актов — тоже')
        self.assertEqual(kernel.config.kernel_config_pending_atomic(), {})
        self.assertEqual(self.read(path)['debug'], DEBUG_OFF)

    async def test_fixed_setting_is_refused_with_a_reason_and_the_file_is_untouched(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        before = self.read(path)
        outcome = await kernel.config.kernel_config_async(notification_ring=512)
        self.assertEqual(outcome.applied, ())
        self.assertEqual(outcome.pending, ())
        self.assertEqual(len(outcome.refused), 1)
        self.assertEqual(outcome.refused[0][0], 'notification_ring')
        self.assertIn('извне не меняется', outcome.refused[0][1])
        self.assertEqual(self.read(path), before)
        self.assertEqual(kernel.settings.notification_ring, 256)
        self.assertTrue(self.notifications(kernel, 'config.refused', SEVERITY_WARNING))

    async def test_unknown_name_and_invalid_value_refuse_the_whole_call_before_any_write(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        before = self.read(path)
        with self.assertRaises(KernelConfigError) as caught:
            await kernel.config.kernel_config_async(kernel_language='en', no_such_setting_0905=1)
        self.assertIn('no_such_setting_0905', str(caught.exception))
        with self.assertRaises(KernelConfigError) as caught:
            await kernel.config.kernel_config_async(kernel_language='klingon')
        self.assertIn('kernel_language', str(caught.exception))
        with self.assertRaises(KernelConfigError) as caught:
            await kernel.config.kernel_config_async(world_lock_self_release=0.5)
        self.assertIn('world_lock_self_release', str(caught.exception), 'инварианты проверяются целиком, как при старте')
        self.assertEqual(self.read(path), before, 'файл не тронут')
        self.assertEqual(kernel.config.kernel_config_pending_atomic(), {})

    async def test_veto_refuses_the_call_with_the_vetoers_reason(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        before = self.read(path)
        seen = []

        def guard(payload):
            seen.append(dict(payload.changes))
            return HandlerResult.veto('язык меняет только администратор')
        with as_module('guard'):
            kernel.events.kernel_subscribe_atomic(CONFIG_CHANGING, guard, FORM_SYNC)
        with self.assertRaises(KernelConfigError) as caught:
            await kernel.config.kernel_config_async(kernel_language='en')
        self.assertIn('администратор', str(caught.exception))
        self.assertEqual(seen, [{'kernel_language': 'en'}])
        self.assertEqual(self.read(path), before)
        self.assertEqual(kernel.config.kernel_config_pending_atomic(), {})
        self.assertEqual(self.notifications(kernel, 'config.changed'), ())

    async def test_changed_event_carries_what_happened(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        payloads = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(CONFIG_CHANGED, lambda payload: payloads.append(payload), FORM_SYNC)
        await kernel.config.kernel_config_async(kernel_language='en', debug=DEBUG_OFF)
        self.assertEqual(len(payloads), 1)
        self.assertEqual(payloads[0].applied, ('debug',))
        self.assertEqual(payloads[0].pending, ('kernel_language',))
        self.assertTrue(payloads[0].persisted)
        self.assertEqual(dict(payloads[0].changes), {'kernel_language': 'en', 'debug': DEBUG_OFF})

    async def test_embedded_kernel_without_a_file_keeps_pending_in_memory(self):
        kernel = self.make_modules_kernel(debug=DEBUG_MINIMAL)
        self.assertIsNone(kernel.launch_configuration)
        outcome = await kernel.config.kernel_config_async(kernel_language='en', debug=DEBUG_OFF)
        self.assertEqual((outcome.applied, outcome.pending, outcome.persisted), (('debug',), ('kernel_language',), False))
        self.assertEqual(kernel.settings.debug, DEBUG_OFF, 'live применён и без файла')
        self.assertEqual(kernel.config.kernel_config_pending_atomic(), {'kernel_language': 'en'},
                         'хозяин читает это перед перезапуском и сохраняет сам')
        self.assertIn('не записано', str(self.notifications(kernel, 'config.changed', SEVERITY_INFO)[0].payload))

    async def test_the_file_written_by_the_kernel_starts_the_next_kernel_with_the_new_language(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        await kernel.config.kernel_config_async(kernel_language='en')
        kernel.shutdown()
        values = self.read(path)
        values.pop('unrelated')
        restarted = Kernel(settings=KernelSettings(block_swap_dir=self.tmp_dir(), **values))
        self.addCleanup(lambda: restarted.shutdown() if restarted.is_alive() else None)
        self.assertEqual(restarted.language, 'en')
        self.assertEqual(restarted.config.kernel_config_pending_atomic(), {}, 'после перезапуска ожидающих нет')


class ConfigThroughContextTest(_ConfigMixin, ModulesAsyncContractCase):
    async def test_the_file_is_written_by_the_calling_module_through_a_temporary_file(self):
        """ТЗ 1.15ж, пакет 1.12 (5.4б, M-11): акты записи идут под кадром вызывающего модуля — события актов называют
        его (след «кто тронул»); тело пишется во временный файл рядом и переименовывается поверх исходного."""
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        self.load(kernel, 'settings')
        ctx = module_state('settings_demo').CTX
        calls = []
        with as_module('watcher'):
            for event in (ACT_RUN_BEFORE, ASYNC_ACT_RUN_BEFORE):
                kernel.events.kernel_subscribe_atomic(
                    event, lambda payload: calls.append((payload.act, payload.caller, payload.arguments)), FORM_SYNC)
        await ctx.kernel_config_async(kernel_language='en')
        by_act = {act: (caller, arguments) for act, caller, arguments in calls}
        self.assertIn('fs.file.write_async', by_act)
        self.assertIn('fs.file.rename', by_act)
        self.assertEqual({caller for _, caller, _ in calls}, {'settings_demo'}, 'все акты записи — от имени вызывающего')
        temporary = by_act['fs.file.write_async'][1][0]
        self.assertNotEqual(temporary, path, 'запись — во временный файл')
        self.assertEqual(os.path.dirname(temporary), os.path.dirname(path))
        self.assertEqual(tuple(by_act['fs.file.rename'][1][:2]), (temporary, path))
        self.assertFalse(os.path.exists(temporary))
        self.assertEqual(self.read(path)['kernel_language'], 'en')

    async def test_module_asks_through_its_context_and_is_named_as_the_initiator(self):
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        self.load(kernel, 'settings')
        ctx = module_state('settings_demo').CTX
        payloads = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(CONFIG_CHANGING, lambda payload: payloads.append(payload), FORM_SYNC)
        outcome = await ctx.kernel_config_async(kernel_language='en')
        self.assertEqual(outcome.pending, ('kernel_language',))
        self.assertEqual(payloads[0].initiator, 'settings_demo', 'инициатор — модуль из кадра контекста')
        self.assertEqual(ctx.kernel_config_pending_atomic(), {'kernel_language': 'en'})
