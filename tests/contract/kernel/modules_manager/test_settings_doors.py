# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пять дверей настроек (ТЗ `TZ_kernel_settings_storage_and_timers` §2–§4): умолчания — файл поставки, только
чтение; текущие — в папке настроек пользователя, только изменённые ключи; чтение — копия `Settings`, запись — дверью
с изменённой копией; ядро — теми же дверями (`target=None`).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import tomllib

from kernel.launch_config import LaunchConfiguration
from kernel.modules import (ModuleNotLoadedError, ModuleSettingsError, SettingsChangedError, SettingsValueError,
                            SettingsWriteOutcome)
from kernel.modules.settings_model import Settings
from kernel.settings import KernelSettings
from tests._support import world
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, module_state, set_dir,
                                                            writable_set_folder)

MODULE = 'settings_writable'


class _DoorsMixin:
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), self.folder, dirs_exist_ok=True)
        self.settings_dir = self.tmp_dir()
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                               kernel_language='ru')
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.modules = self.kernel.modules
        self.ctx = module_state(MODULE).CTX
        self.defaults_path = os.path.join(self.folder, MODULE, 'settings.toml')
        self.defaults_bytes = world.read_bytes(self.defaults_path)
        self.current_path = os.path.join(self.settings_dir, 'modules', MODULE, 'settings.toml')

    def current(self):
        return tomllib.loads(world.read_text(self.current_path))


class ReadTest(_DoorsMixin, ModulesAsyncContractCase):
    async def test_shipped_entity_outside_its_template_is_reported_on_read(self):
        defaults = world.read_text(self.defaults_path)
        world.write_text(self.defaults_path, defaults + '''
#@ type = "entities"
#@ template.url = { default = "" }
[providers]
[providers.alpha]
url = "here"
limit = 1
''')
        with self.assertRaisesRegex(ModuleSettingsError, r'providers\.alpha\.limit'):
            await self.modules.kernel_read_settings_async(MODULE)

    async def test_array_of_entities_without_a_write_path_is_exported_readonly(self):
        defaults = world.read_text(self.defaults_path)
        world.write_text(self.defaults_path, defaults + '''
#@ type = "entities"
#@ template.name = { default = "" }
[[peers]]
name = "one"
''')
        settings = await self.modules.kernel_read_settings_async(MODULE)
        self.assertFalse(settings.node('peers').entity_write['writable'])
        with self.assertRaises(SettingsValueError):
            settings.set('peers', [{'name': 'two'}])

    async def test_without_current_file_it_is_the_defaults(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        self.assertIsInstance(settings, Settings)
        self.assertEqual(settings.target, MODULE)
        self.assertEqual(settings.get(('limits', 'max_items')), 3)
        self.assertEqual(settings.defaults_path, self.defaults_path)
        self.assertEqual(settings.current_path, self.current_path)
        self.assertFalse(world.exists(self.current_path), 'чтение файлов не создаёт')
        self.assertFalse(settings.node(('limits', 'max_items')).changed)

    async def test_dir_door(self):
        self.assertEqual(self.modules.kernel_get_settings_dir_atomic(), self.settings_dir)
        self.assertEqual(self.ctx.kernel_get_settings_dir_atomic(), self.settings_dir)

    async def test_unknown_module(self):
        with self.assertRaises(ModuleNotLoadedError):
            await self.modules.kernel_read_settings_async('no_such_module_0905')

    async def test_context_reads_any_module(self):
        settings = await self.ctx.kernel_read_settings_async(MODULE)
        self.assertEqual(settings.get(('limits', 'label')), 'demo')


class WriteTest(_DoorsMixin, ModulesAsyncContractCase):
    async def test_write_keeps_defaults_and_stores_only_the_change(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 1992)
        outcome = await self.modules.kernel_write_settings_async(settings)
        self.assertIsInstance(outcome, SettingsWriteOutcome)
        self.assertEqual(outcome.pending, ('limits.max_items',))
        self.assertEqual(self.current(), {'limits': {'max_items': 1992}}, 'в текущем файле — только изменённое')
        self.assertEqual(world.read_bytes(self.defaults_path), self.defaults_bytes, 'умолчания не тронуты')
        again = await self.modules.kernel_read_settings_async(MODULE)
        self.assertEqual(again.get(('limits', 'max_items')), 1992)
        self.assertTrue(again.node(('limits', 'max_items')).changed)
        self.assertTrue(again.changed_since_start)
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3,
                         'рабочую копию ядро само не подменяет — модуль принимает по событию')

    async def test_reset_removes_the_key(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 5)
        settings.set(('limits', 'label'), 'x')
        await self.modules.kernel_write_settings_async(settings)
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.reset(('limits', 'max_items'))
        await self.modules.kernel_write_settings_async(settings)
        self.assertEqual(self.current(), {'limits': {'label': 'x'}})
        self.assertEqual((await self.modules.kernel_read_settings_async(MODULE)).get(('limits', 'max_items')), 3)

    async def test_copy_is_a_value(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'label'), 'mine')
        fresh = await self.modules.kernel_read_settings_async(MODULE)
        self.assertEqual(fresh.get(('limits', 'label')), 'demo', 'чужая копия не видна, пока не записана')
        written = settings.copy()
        await self.modules.kernel_write_settings_async(written)
        written.set(('limits', 'label'), 'later')
        self.assertEqual(self.current()['limits']['label'], 'mine', 'правка после записи не попадает в файл')

    async def test_stamp_refuses_a_changed_file(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'ratio'), 0.25)
        await self.modules.kernel_write_settings_async(settings)
        stale = await self.modules.kernel_read_settings_async(MODULE)
        world.write_text(self.current_path, world.read_text(self.current_path) + '\n# правка руками\n')
        stale.set(('limits', 'ratio'), 0.75)
        with self.assertRaises(SettingsChangedError):
            await self.modules.kernel_write_settings_async(stale)
        self.assertEqual(self.current()['limits']['ratio'], 0.25)

    async def test_checks(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        for path, value in ((('limits', 'nope'), 1), (('limits', 'max_items'), 'x'), (('module', 'name'), 'y')):
            with self.assertRaises(SettingsValueError, msg=path):
                settings.set(path, value)
        settings.set(('tool_timeouts', 'sleeper'), 9)
        outcome = await self.modules.kernel_write_settings_async(settings)
        self.assertEqual(outcome.pending, ('tool_timeouts.sleeper',))

    async def test_backup_generation_and_broken_file(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 10)
        await self.modules.kernel_write_settings_async(settings)
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 20)
        await self.modules.kernel_write_settings_async(settings)
        self.assertEqual(tomllib.loads(world.read_text(self.current_path + '.1')), {'limits': {'max_items': 10}})
        world.write_text(self.current_path, '[limits\nбитый')
        got = await self.modules.kernel_read_settings_async(MODULE)
        self.assertEqual(got.get(('limits', 'max_items')), 10, 'битый текущий — читается прошлая версия')
        self.assertTrue(self.notifications(self.kernel, 'modules.settings_file_broken'))
        got.set(('limits', 'max_items'), 30)
        await self.modules.kernel_write_settings_async(got)
        self.assertTrue(world.exists(self.current_path + '.broken'), 'битый файл не затёрт, а отложен')
        self.assertEqual(self.current(), {'limits': {'max_items': 30}})

    async def test_default_door_ignores_current(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 77)
        await self.modules.kernel_write_settings_async(settings)
        defaults = await self.modules.kernel_read_default_settings_async(MODULE)
        self.assertEqual(defaults.get(('limits', 'max_items')), 3)


class KernelTargetTest(_DoorsMixin, ModulesAsyncContractCase):
    async def test_kernel_reads_and_writes_by_the_same_doors(self):
        settings = await self.modules.kernel_read_settings_async(None)
        self.assertIsNone(settings.target)
        self.assertEqual(settings.get('lock_quantum'), KernelSettings().lock_quantum,
                         'чтение — файлы (умолчания и текущий), а не живой объект ядра')
        self.assertIsNotNone(settings.node('lock_quantum').apply_class)
        settings.set('event_cascade_limit', 20)
        settings.set('notification_ring', 512)
        outcome = await self.modules.kernel_write_settings_async(settings)
        self.assertEqual(outcome.pending, ('event_cascade_limit',), 'restart — после перезапуска')
        self.assertEqual(outcome.refused, ('notification_ring',), 'fixed — извне не меняется')
        current = tomllib.loads(world.read_text(os.path.join(self.settings_dir, 'kernel', 'settings.toml')))
        self.assertEqual(current, {'event_cascade_limit': 20}, 'отказанное не записано')


class WithoutSettingsDirTest(ModulesAsyncContractCase):
    async def test_defaults_only_and_writes_refused(self):
        folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), folder, dirs_exist_ok=True)
        kernel = self.make_modules_kernel()
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        settings = await kernel.modules.kernel_read_settings_async(MODULE)
        self.assertIsNone(settings.current_path)
        settings.set(('limits', 'max_items'), 4)
        with self.assertRaises(ModuleSettingsError):
            await kernel.modules.kernel_write_settings_async(settings)
        self.assertIsNone(kernel.modules.kernel_get_settings_dir_atomic())


class KernelDefaultsFileTest(ModulesAsyncContractCase):
    """Файл умолчаний ядра в поставке (вопрос В4): значения совпадают с умолчаниями `KernelSettings`, ни одно поле не
    пропущено — у поля без значения (`None`) разметка «про запас»; разметка разбирается без ошибок."""

    async def test_defaults_file_matches_the_code(self):
        from kernel.lib.settings_markup import blocks, scan
        from kernel.settings import KERNEL_DEFAULTS_PATH
        text = world.read_text(KERNEL_DEFAULTS_PATH)
        values = tomllib.loads(text)
        spares = {block.path[0] for block in blocks(scan(text)) if block.kind == 'spare'}
        errors = [block for block in blocks(scan(text)) if block.error or block.kind == 'orphan']
        self.assertEqual(errors, [])
        defaults = KernelSettings()
        for name in KernelSettings.__slots__:
            expected = getattr(defaults, name)
            if expected is None:
                self.assertIn(name, spares, f'{name}: без значения — разметка «про запас»')
                self.assertNotIn(name, values)
                continue
            self.assertIn(name, values, name)
            got = tuple(values[name]) if isinstance(expected, tuple) else values[name]
            self.assertEqual(got, expected, name)
        self.assertEqual(set(values) | spares, set(KernelSettings.__slots__), 'лишних имён нет')


class FullCopyTest(_DoorsMixin, ModulesAsyncContractCase):
    async def asyncSetUp(self):
        await ModulesAsyncContractCase.asyncSetUp(self)
        self.folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), self.folder, dirs_exist_ok=True)
        self.settings_dir = self.tmp_dir()
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                               kernel_language='ru', settings_storage='full_copy')
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.modules = self.kernel.modules
        self.defaults_path = os.path.join(self.folder, MODULE, 'settings.toml')
        self.current_path = os.path.join(self.settings_dir, 'modules', MODULE, 'settings.toml')

    async def test_first_write_copies_the_defaults_with_comments(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 12)
        await self.modules.kernel_write_settings_async(settings)
        text = world.read_text(self.current_path)
        self.assertIn('# потолок', text, 'комментарии умолчаний — в копии')
        current = tomllib.loads(text)
        self.assertEqual(current['limits']['max_items'], 12)
        self.assertEqual(current['limits']['label'], 'demo', 'полная копия')
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.reset(('limits', 'max_items'))
        await self.modules.kernel_write_settings_async(settings)
        self.assertEqual(tomllib.loads(world.read_text(self.current_path))['limits']['max_items'], 3,
                         'сброс в полной копии — пишет умолчание')

    async def test_a_new_default_key_is_read_from_the_defaults(self):
        settings = await self.modules.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 12)
        await self.modules.kernel_write_settings_async(settings)
        world.write_text(self.defaults_path, world.read_text(self.defaults_path).replace(
            'label = "demo"', 'label = "demo"\nfresh = 1992'))
        settings = await self.modules.kernel_read_settings_async(MODULE)
        self.assertEqual(settings.get(('limits', 'fresh')), 1992)


class DisableModuleTest(ModulesAsyncContractCase):
    """Отключить модуль человек может своим текущим файлом — `[module].disabled` (решение архитектора 28.10); прочий
    паспорт — только из поставки."""

    async def test_disabled_in_the_current_file_disables_the_module_at_load(self):
        from kernel.modules import STATE_DISABLED
        folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), folder, dirs_exist_ok=True)
        settings_dir = self.tmp_dir()
        path = os.path.join(settings_dir, 'modules', MODULE, 'settings.toml')
        world.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, '[module]\ndisabled = true\n')
        kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=settings_dir))
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        self.assertEqual(self.info(kernel, MODULE).state, STATE_DISABLED)

    async def test_the_door_writes_disabled_and_refuses_the_rest_of_the_passport(self):
        folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), folder, dirs_exist_ok=True)
        settings_dir = self.tmp_dir()
        kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=settings_dir))
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        settings = await kernel.modules.kernel_read_settings_async(MODULE)
        with self.assertRaises(SettingsValueError):
            settings.set(('module', 'priority'), 5)
        with self.assertRaises(SettingsValueError):
            settings.set(('module', 'disabled'), 'yes')
        settings.set(('module', 'disabled'), True)
        await kernel.modules.kernel_write_settings_async(settings)
        current = tomllib.loads(world.read_text(os.path.join(settings_dir, 'modules', MODULE, 'settings.toml')))
        self.assertEqual(current, {'module': {'disabled': True}})
