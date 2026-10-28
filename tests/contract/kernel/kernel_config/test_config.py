# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е-0 §3: изменение настроек ядра — внутренняя ручка `kernel_config_async(**changes)`: класс каждой настройки
(`live` — сразу и в файл; `restart` — в файл, вступит после перезапуска; `fixed` — отказ с причиной), те же валидаторы,
что при старте, вето событием `config_changing_atomic`, запись текущего файла ядра в папке пользователя с сохранением
комментариев, `kernel_config_pending_atomic`, встроенное ядро без папки — `pending` в памяти. Модуль меняет настройки
ядра дверью записи настроек (`target=None`; ТЗ `TZ_kernel_settings_storage_and_timers`, вопрос В9)."""
import os

from kernel.config import (CONFIG_FIXED, CONFIG_LIVE, CONFIG_RESTART, CONFIG_CHANGED, CONFIG_CHANGING, ConfigOutcome,
                           KernelConfigError, config_class_of)
from kernel.events import FORM_SYNC, HandlerResult
from kernel.kernel import Kernel
from kernel.launch_config import LaunchConfiguration
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import KernelSettings
from sync.settings import DEBUG_MINIMAL, DEBUG_OFF
from tests._support import world
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state

SETTINGS_TEXT = '''# настройки ядра стенда
kernel_language = "ru"   # язык
debug = "minimal"
snapshot_facts_period = 5.0  # период фактов
'''


class _ConfigMixin:
    def settings_file(self, text=SETTINGS_TEXT):
        """Текущий файл ядра в папке настроек (`<папка>/kernel/settings.toml`) с текстом `text`."""
        path = os.path.join(self.tmp_dir(), 'kernel', 'settings.toml')
        world.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, text)
        return path

    def kernel_with_file(self, path, **overrides):
        overrides.setdefault('debug', DEBUG_MINIMAL)
        overrides.setdefault('kernel_language', 'ru')           # как в `SETTINGS_TEXT`: объект и файл — одно
        settings_dir = os.path.dirname(os.path.dirname(path))
        return self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=settings_dir), **overrides)

    @staticmethod
    def read(path):
        return world.read_toml(path)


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
        text = world.read_text(path)
        line = next(line for line in text.splitlines() if line.startswith('kernel_language'))
        self.assertTrue(line.startswith('kernel_language = "en"') and line.endswith('# язык'), line)
        self.assertIn('# настройки ядра стенда', text)
        self.assertEqual(self.read(path)['snapshot_facts_period'], 5.0, 'прочие строки целы')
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
        restarted = Kernel(settings=KernelSettings(block_swap_dir=self.tmp_dir(), **values))
        self.addCleanup(lambda: restarted.shutdown() if restarted.is_alive() else None)
        self.assertEqual(restarted.language, 'en')
        self.assertEqual(restarted.config.kernel_config_pending_atomic(), {}, 'после перезапуска ожидающих нет')


class ConfigThroughContextTest(_ConfigMixin, ModulesAsyncContractCase):
    async def test_module_writes_kernel_settings_by_the_settings_door_and_is_named_as_the_initiator(self):
        """Ручки `kernel_config_async` у контекста нет: модуль читает копию настроек ядра (`target=None`), меняет и
        пишет той же дверью, что и настройки модулей; проверки, вето и классы — те же, инициатор — модуль."""
        path = self.settings_file()
        kernel = self.kernel_with_file(path)
        self.load(kernel, 'settings')
        ctx = module_state('settings_demo').CTX
        self.assertFalse(hasattr(ctx, 'kernel_config_async'))
        payloads = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(CONFIG_CHANGING, lambda payload: payloads.append(payload), FORM_SYNC)
        settings = await ctx.kernel_read_settings_async(None)
        settings.set('kernel_language', 'en')
        outcome = await ctx.kernel_write_settings_async(settings)
        self.assertEqual(outcome.pending, ('kernel_language',))
        self.assertEqual(payloads[0].initiator, 'settings_demo', 'инициатор — модуль из кадра контекста')
        self.assertEqual(ctx.kernel_config_pending_atomic(), {'kernel_language': 'en'})
        self.assertEqual(self.read(path)['kernel_language'], 'en')
        self.assertIn('# язык', world.read_text(path), 'комментарии текущего файла целы')
