# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секретные поля настроек (ТЗ `TZ_kernel_protected_settings` §2.8; решения архитектора 26.10 и 27.10; ТЗ
`TZ_kernel_settings_storage_and_timers` §3.3): поле с разметкой `type = "secret"` открытым текстом на диске не
живёт — значение в защищённых настройках модуля (в папке настроек пользователя), в текущем файле `""`; в объекте
настроек значения нет вообще — только признак «задан». Вписанное руками в текущий файл ядро забирает при загрузке, при
чтении и наблюдателем; вписанное в файл умолчаний поставки не используется — ERROR (файл поставки ядро не пишет).
Задать секрет — одной дверью поля; стереть — ею же (`""`) или `clear_secret` в копии.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**"""
import os
import tomllib

from kernel.launch_config import LaunchConfiguration
from kernel.modules import ModuleNotLoadedError, ModuleSettingsError
from tests._support import world
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, module_state, set_dir,
                                                            writable_set_folder)

OWNER = 'secret_owner'
HAND = 'sk-hand-1992-alpha'


class _SecretsCase(ModulesAsyncContractCase):
    OVERRIDES = {}
    #: Текущий файл модуля до загрузки (`None` — нет).
    CURRENT = None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_secrets')
        world.copy_tree(set_dir('settings_secrets'), self.folder, dirs_exist_ok=True)
        self.settings_dir = self.tmp_dir()
        self.store_dir = os.path.join(self.settings_dir, 'modules', OWNER)
        self.path = os.path.join(self.store_dir, 'settings.toml')
        self.defaults_path = os.path.join(self.folder, OWNER, 'settings.toml')
        if self.CURRENT is not None:
            world.makedirs(self.store_dir, exist_ok=True)
            world.write_text(self.path, self.CURRENT)
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                               **self.OVERRIDES)
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.ctx = module_state(OWNER).CTX

    def secret(self, *path):
        return self.ctx.kernel_get_settings_secret_non_atomic(path)

    def current(self):
        return world.read_text(self.path) if world.exists(self.path) else None


class DefaultsSecretTest(_SecretsCase):
    async def test_secret_typed_into_the_defaults_is_not_used_and_the_file_is_untouched(self):
        self.assertIn(HAND, world.read_text(self.defaults_path), 'файл поставки ядро не пишет')
        self.assertTrue(self.notifications(self.kernel, 'modules.settings_secret_in_defaults'))
        loud = self.notifications(self.kernel, 'modules.settings_secret_in_defaults')[0]
        self.assertNotIn(HAND, str(loud.payload), 'значение в тексте оповещения не повторяется')
        self.assertEqual(self.secret('providers', 'alpha', 'token'), (False, None))
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['providers']['alpha']['token'], '')
        self.assertIsNone(self.current(), 'текущий файл не создаётся')


class HarvestAtLoadTest(_SecretsCase):
    CURRENT = '[providers.alpha]\ntoken = "typed-at-load"   # вписан руками\n'

    async def test_hand_entered_secret_in_the_current_file_moves_into_the_store(self):
        self.assertEqual(self.secret('providers', 'alpha', 'token'), (True, 'typed-at-load'))
        self.assertNotIn('typed-at-load', self.current())
        self.assertFalse(world.exists(self.path + '.1'), 'открытый ключ не копируется в резервный TOML')
        self.assertIn('# вписан руками', self.current(), 'комментарий цел')
        self.assertEqual(tomllib.loads(self.current()), {'providers': {'alpha': {'token': ''}}})
        self.assertNotIn(b'typed-at-load', world.read_bytes(os.path.join(self.store_dir, 'settings.bin')))
        self.assertFalse(world.exists(os.path.join(self.folder, OWNER, 'settings.bin')),
                         'хранилище — в папке настроек, не в папке модуля')
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['providers']['alpha']['token'], '')


class ReadTest(_SecretsCase):
    async def test_object_has_no_secret_values(self):
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), 'set-1992')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        node = settings.node('api_token')
        self.assertEqual((node.value, node.secret, node.secret_set), ('', True, True))
        self.assertNotIn('set-1992', repr(settings.values()))
        beta = settings.node(('providers', 'beta', 'token'))
        self.assertEqual((beta.secret, beta.secret_set), (True, False))
        self.assertEqual(settings.get('plain'), 'visible')

    async def test_read_harvests_what_was_typed_in_while_running(self):
        world.makedirs(self.store_dir, exist_ok=True)
        world.write_text(self.path, 'api_token = "typed-1992"\n')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        self.assertTrue(settings.node('api_token').secret_set)
        self.assertEqual(tomllib.loads(self.current()), {'api_token': ''})
        self.assertEqual(self.secret('api_token'), (True, 'typed-1992'))


class WriteTest(_SecretsCase):
    async def test_clear_secret_through_the_copy(self):
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), 'to-clear')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        settings.clear_secret('api_token')
        settings.set('plain', 'changed')
        outcome = await self.kernel.modules.kernel_write_settings_async(settings)
        self.assertEqual(outcome.pending, ('plain',))
        self.assertEqual(self.secret('api_token'), (False, None))
        self.assertNotIn('api_token', tomllib.loads(self.current()))


class SetSecretDoorTest(_SecretsCase):
    """Одно секретное поле — одной дверью: значение в хранилище, в текущем файле его нет."""

    async def set(self, path, value, target=OWNER):
        return await self.kernel.modules.kernel_set_settings_secret_async(target, path, value)

    async def test_value_goes_to_the_store_and_no_file_is_written(self):
        await self.set(('providers', 'beta', 'token'), 'beta-1992')
        self.assertEqual(self.secret('providers', 'beta', 'token'), (True, 'beta-1992'))
        self.assertIsNone(self.current(), 'текущий файл не нужен')

    async def test_readonly_secret_field_checks_the_same_rule_for_setting_and_clearing(self):
        defaults = world.read_text(self.defaults_path)
        self.addCleanup(world.write_text, self.defaults_path, defaults)
        world.write_text(self.defaults_path, defaults.replace('template.token = { type = "secret"',
            'template.token = { readonly = true, type = "secret"'))
        path = ('providers', 'beta', 'token')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        for value in ('sample', ''):
            with self.assertRaisesRegex(ModuleSettingsError, 'только для чтения'):
                await self.set(path, value)
        with self.assertRaisesRegex(ModuleSettingsError, 'только для чтения'):
            settings.clear_secret(path)
        self.assertEqual(self.secret(*path), (False, None))

    async def test_empty_clears(self):
        await self.set(('api_token',), 'x-1992')
        await self.set(('api_token',), '')
        self.assertEqual(self.secret('api_token'), (False, None))

    async def test_door_value_wins_over_one_typed_into_the_current_file(self):
        world.makedirs(self.store_dir, exist_ok=True)
        world.write_text(self.path, 'api_token = "typed-0905"\n')
        await self.set(('api_token',), 'door-0x7c8')
        self.assertEqual(self.secret('api_token'), (True, 'door-0x7c8'))
        self.assertEqual(tomllib.loads(self.current()), {'api_token': ''}, 'вписанное руками стёрто')

    async def test_context_door_targets_any_module(self):
        await self.ctx.kernel_set_settings_secret_async(OWNER, ('api_token',), 'ctx-1992')
        self.assertEqual(self.secret('api_token'), (True, 'ctx-1992'))

    async def test_refusals(self):
        for path in (('plain',), ('providers', 'gamma', 'token'), ('providers', 'beta', 'url'), ('module', 'name')):
            with self.subTest(path=path), self.assertRaises(ModuleSettingsError) as caught:
                await self.set(path, 'x-1992')
            self.assertNotIn('x-1992', str(caught.exception))
        with self.assertRaises(ModuleNotLoadedError):
            await self.set(('api_token',), 'x', target='no_such_module_0905')
        for path, value in ((('api_token',), 1992), ('api_token', 'x'), ((), 'x')):
            with self.subTest(path=path, value=value), self.assertRaises(TypeError):
                await self.set(path, value)
        self.assertEqual(self.secret('api_token'), (False, None))


class WatcherTest(_SecretsCase):
    """Вписанное руками в текущий файл на ходу забирает и наблюдатель настроек; в событие секрет не попадает."""

    OVERRIDES = {'kernel_clock_period_ms': 50}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from kernel.events import FORM_SYNC
        from kernel.modules.model import MODULE_SETTINGS_CHANGED
        from tests._support.frames import as_module
        self.kernel.kernel_attach_event_loop_non_atomic()
        self.events = []
        with as_module('tester'):
            self.kernel.events.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, self.events.append, FORM_SYNC)

    async def test_typed_in_while_running_is_taken_and_never_in_the_event(self):
        from tests._support.waiting import wait_until_async
        world.makedirs(self.store_dir, exist_ok=True)
        world.write_text(self.path, 'api_token = "typed-0905"\nplain = "seen"\n')
        self.assertTrue(await wait_until_async(lambda: self.secret('api_token') == (True, 'typed-0905'), 9))
        self.assertTrue(await wait_until_async(lambda: 'typed-0905' not in (self.current() or ''), 9))
        for event in self.events:
            self.assertEqual(event.values.get('api_token'), '', 'в событии секрета нет')


class ChildWorldDoesNotHarvestTest(ModulesAsyncContractCase):
    """Мир-ребёнок секреты из текущего файла не забирает: файл — общий с родителем (тот забрал при своей загрузке)
    или, у контейнера, только на чтение; копия настроек модуля — без секретов всё равно."""

    async def test_child_keeps_the_file_and_blanks_the_copy(self):
        from tests.contract.kernel.process_rooms._support import ChannelsAsyncContractCase
        folder = writable_set_folder('settings_secrets')
        world.copy_tree(set_dir('settings_secrets'), folder, dirs_exist_ok=True)
        settings_dir = self.tmp_dir()
        path = os.path.join(settings_dir, 'modules', OWNER, 'settings.toml')
        world.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, 'api_token = "child-sees-1992"\n')
        kernel, _up = ChannelsAsyncContractCase.make_channels_kernel(
            self, uplink='native', launch=LaunchConfiguration.parse(['--root_room=channel',
                                                                     f'--settings_dir={settings_dir}']))
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        self.assertIn('child-sees-1992', world.read_text(path), 'файл ребёнок не трогает')
        self.assertEqual(module_state(OWNER).CTX.kernel_get_module_settings_atomic()['api_token'], '')


class EntityWriteTest(_SecretsCase):
    """Набор сущностей (`[providers]`): поле сущности, которой нет в умолчаниях — заведённой в этой же копии или
    раньше, в текущем файле, — пишется так же, как поле сущности поставки (ТЗ `TZ_kernel_settings_storage_and_timers`
    §3.2: набор сущностей хранится целиком)."""

    async def test_rename_cannot_displace_an_existing_secret_owner(self):
        path = ('providers', 'beta', 'token')
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, path, 'existing-example')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        before = settings.get('providers')
        with self.assertRaisesRegex(ModuleSettingsError, 'уже занято'):
            settings.set_entities('providers', before, {'beta': before['alpha']}, {'beta': 'alpha'})
        self.assertEqual(self.secret(*path), (True, 'existing-example'))
        self.assertEqual(settings.get('providers'), before)

    async def test_new_entity_and_its_field_in_one_copy(self):
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        table = settings.get('providers')
        table['gamma'] = {'url': 'https://gamma.invalid'}
        settings.set('providers', table)
        settings.set(('providers', 'gamma', 'url'), 'https://gamma-0905.invalid')
        await self.kernel.modules.kernel_write_settings_async(settings)
        again = await self.kernel.modules.kernel_read_settings_async(OWNER)
        self.assertEqual(again.get(('providers', 'gamma', 'url')), 'https://gamma-0905.invalid')

    async def test_field_of_an_entity_that_lives_only_in_the_current_file(self):
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        table = settings.get('providers')
        table['delta'] = {'url': 'https://delta.invalid'}
        settings.set('providers', table)
        await self.kernel.modules.kernel_write_settings_async(settings)
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        settings.set(('providers', 'delta', 'url'), 'https://delta-1992.invalid')
        await self.kernel.modules.kernel_write_settings_async(settings)
        again = await self.kernel.modules.kernel_read_settings_async(OWNER)
        self.assertEqual(again.get(('providers', 'delta', 'url')), 'https://delta-1992.invalid')
        self.assertIn('alpha', again.get('providers'), 'сущности поставки в наборе остались')

    async def test_saving_a_known_field_preserves_an_unlisted_field_from_the_current_file(self):
        from kernel.modules.errors import SettingsValueError

        world.makedirs(self.store_dir, exist_ok=True)
        world.write_text(self.path, '[providers.alpha]\nurl = "old"\nlegacy = {enabled = true}\n')
        modules = self.kernel.modules
        settings = await modules.kernel_read_settings_async(OWNER)
        rules = settings.node('providers').entity_write
        self.assertTrue(rules['fields']['url'])
        self.assertFalse(rules['other_fields'])
        table = settings.get('providers')
        table['alpha']['url'] = 'new'
        settings.set('providers', table)
        await modules.kernel_write_settings_async(settings)
        fresh = await modules.kernel_read_settings_async(OWNER)
        self.assertEqual(fresh.get('providers.alpha'), {'url': 'new', 'legacy': {'enabled': True}})
        table['alpha'].pop('legacy')
        with self.assertRaises(SettingsValueError):
            fresh.set('providers', table)


class EntityRebaseTest(_SecretsCase):
    """ТЗ §10 п.3: `rebase` у набора сущностей кладёт на свежий набор только разницу копии (по сущностям и полям) —
    правка человека в соседней сущности, сделанная между чтением и записью, не затирается."""

    async def test_rebase_keeps_a_neighbour_entity_change(self):
        modules = self.kernel.modules
        mine = await modules.kernel_read_settings_async(OWNER)
        human = await modules.kernel_read_settings_async(OWNER)
        human.set(('providers', 'alpha', 'url'), 'https://alpha-human-1992.invalid')
        await modules.kernel_write_settings_async(human)
        table = mine.get('providers')
        table['gamma'] = {'url': 'https://gamma-0905.invalid'}
        mine.set('providers', table)
        mine.set(('providers', 'beta', 'url'), 'https://beta-mine.invalid')
        await modules.kernel_write_settings_async(mine, rebase=True)
        fresh = (await modules.kernel_read_settings_async(OWNER)).get('providers')
        self.assertEqual(fresh['alpha']['url'], 'https://alpha-human-1992.invalid', 'правка человека цела')
        self.assertEqual(fresh['beta']['url'], 'https://beta-mine.invalid')
        self.assertEqual(fresh['gamma']['url'], 'https://gamma-0905.invalid')


class SecretEventTest(_SecretsCase):
    """ТЗ §10 п.5: смена секрета — изменение настроек модуля: событие с путём ключа в `changed`, без значения; то же
    значение — без события."""

    OVERRIDES = {'kernel_clock_period_ms': 50}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from kernel.events import FORM_SYNC
        from kernel.modules.model import MODULE_SETTINGS_CHANGED
        from tests._support.frames import as_module
        self.kernel.kernel_attach_event_loop_non_atomic()
        self.events = []
        with as_module('tester'):
            self.kernel.events.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, self.events.append, FORM_SYNC)

    def mine(self):
        return [event for event in self.events if event.module == OWNER]

    async def test_secret_door_raises_the_event_once_per_real_change(self):
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), 'door-1992')
        self.assertEqual([event.changed for event in self.mine()], [('api_token',)])
        self.assertEqual(self.mine()[0].values['api_token'], '', 'значения секрета в событии нет')
        self.assertNotIn('door-1992', repr(self.mine()[0].values))
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), 'door-1992')
        self.assertEqual(len(self.mine()), 1, 'то же значение — события нет')
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), '')
        self.assertEqual(len(self.mine()), 2, 'стёрт — событие')

    async def test_hand_typed_secret_raises_the_event(self):
        from tests._support.waiting import wait_until_async
        world.makedirs(self.store_dir, exist_ok=True)
        world.write_text(self.path, 'api_token = "typed-0905"\n')
        self.assertTrue(await wait_until_async(lambda: any('api_token' in e.changed for e in self.mine()), 9))
        self.assertEqual(self.secret('api_token'), (True, 'typed-0905'))

    async def test_clear_secret_in_the_copy_raises_the_event(self):
        await self.kernel.modules.kernel_set_settings_secret_async(OWNER, ('api_token',), 'to-clear-1992')
        settings = await self.kernel.modules.kernel_read_settings_async(OWNER)
        settings.clear_secret('api_token')
        await self.kernel.modules.kernel_write_settings_async(settings)
        self.assertEqual([event.changed for event in self.mine()], [('api_token',), ('api_token',)])

class BindingRecoveryTest(_SecretsCase):
    async def test_reread_recovers_each_side_of_atomic_toml_replace(self):
        from kernel.modules import settings_bindings as bindings
        from kernel.modules import protected, settings_secrets
        alpha = ('providers', 'alpha', 'token')
        beta = ('providers', 'beta', 'token')
        pristine = protected.set_at({}, settings_secrets.store_path(alpha), 'original-example')
        staged, _ = bindings.prepare(pristine, {alpha: (None, None), beta: (alpha, None)}, 'before', 'after', 'new')
        self.assertNotIn('original-example', repr(staged.get(settings_secrets.SECRETS_ROOT, {})))
        modules = self.kernel.modules
        for actual, wanted in [('before', alpha), ('after', beta), ('manual', None)]:
            text = self.current()
            previous = bindings.fingerprint(text)
            version, _, _, records = staged[bindings.PENDING]
            ledger = {**staged, bindings.PENDING: (version, previous if actual == 'before' else 'before',
                                                   previous if actual == 'after' else 'after', records)}
            modules._protected.update(OWNER, self.store_dir, lambda tree: (ledger, None), sync=False)
            await modules.kernel_read_settings_async(OWNER)
            for path in (alpha, beta):
                self.assertEqual(self.secret(*path), (True, 'original-example') if path == wanted else (False, None))
            self.assertNotIn(bindings.PENDING, modules._protected.load(OWNER, self.store_dir, sync=False))
