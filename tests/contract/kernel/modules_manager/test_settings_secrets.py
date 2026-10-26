# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секретные поля файлов настроек (ТЗ `TZ_kernel_protected_settings` §2.8; решение архитектора 26.10, вариант (б)):
поле с разметкой `type = "secret"` на диске открытым текстом не живёт — значение в защищённых настройках модуля,
в файле `""`. Текст настроек из двери ядра (тул `read_settings`, окно gui) несёт маску `"•••"` у заданного секрета;
запись текста (тул `write_settings`, окно gui): маска — не менять, `""` — стереть, иное — в хранилище. Вписанное руками
ядро забирает при загрузке модуля и при чтении текста. Копия настроек у модуля — секреты всегда `""`; значение — дверью
`kernel_get_settings_secret_*`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**"""
import os

from kernel.modules import SettingsTextError
from tests._support import world
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, module_state, set_dir,
                                                            writable_set_folder)

OWNER = 'secret_owner'
HAND = 'sk-hand-1992-alpha'
MASK = '•••'


class _SecretsCase(ModulesAsyncContractCase):
    OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_secrets')
        world.copy_tree(set_dir('settings_secrets'), self.folder, dirs_exist_ok=True)
        self.key_path = os.path.join(self.tmp_dir(), 'local.bin')
        self.kernel = self.make_modules_kernel(protected_settings_key_path=self.key_path, **self.OVERRIDES)
        self.module_dir = os.path.join(self.folder, OWNER)
        for entry in world.listdir(self.module_dir):
            if entry.startswith('settings.bin') or entry == 'settings.lock':
                world.remove(os.path.join(self.module_dir, entry))
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.ctx = module_state(OWNER).CTX
        self.path = os.path.join(self.module_dir, 'settings.toml')

    def file(self):
        return world.read_text(self.path)

    async def text(self):
        return await self.kernel.modules.kernel_read_settings_text_async(OWNER)

    async def write(self, text, expect=None):
        return await self.kernel.modules.kernel_write_settings_text_async(OWNER, text, expect=expect)


class HarvestAtLoadTest(_SecretsCase):
    async def test_hand_entered_secret_moves_into_the_store(self):
        self.assertNotIn(HAND, self.file(), 'вписанное руками в файле не осталось')
        self.assertIn('token = ""   # вписан руками: ядро забирает при загрузке', self.file(),
                      'на месте — пусто, комментарий цел')
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'alpha', 'token')), (True, HAND))
        self.assertEqual(await self.ctx.kernel_get_settings_secret_async(('providers', 'alpha', 'token')),
                         (True, HAND))
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'beta', 'token')), (False, None))
        self.assertNotIn(HAND.encode(), world.read_bytes(os.path.join(self.module_dir, 'settings.bin')))

    async def test_module_copy_never_holds_secrets(self):
        values = self.ctx.kernel_get_module_settings_atomic()
        self.assertEqual(values['providers']['alpha']['token'], '')
        self.assertEqual(values['plain'], 'visible')


class ReadTextTest(_SecretsCase):
    async def test_set_secret_is_masked_unset_is_empty(self):
        text = (await self.text()).text
        self.assertNotIn(HAND, text)
        self.assertIn(f'token = "{MASK}"   # вписан руками', text)
        self.assertIn('api_token = ""', text)
        self.assertIn('[providers.beta]\nurl = "https://beta.invalid"\ntoken = ""', text)
        self.assertIn('plain = "visible"', text, 'не секреты — как есть')

    async def test_read_harvests_what_was_typed_in_while_running(self):
        world.write_text(self.path, self.file().replace('api_token = ""', 'api_token = "typed-1992"'))
        text = (await self.text()).text
        self.assertIn(f'api_token = "{MASK}"', text)
        self.assertIn('api_token = ""', self.file())
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('api_token',)), (True, 'typed-1992'))


class WriteTextTest(_SecretsCase):
    async def test_new_values_go_to_the_store_masks_keep_empty_clears(self):
        text = (await self.text()).text
        text = text.replace('api_token = ""', 'api_token = "new-0905"')
        text = text.replace('[providers.beta]\nurl = "https://beta.invalid"\ntoken = ""',
                            '[providers.beta]\nurl = "https://beta.invalid"\ntoken = "beta-1992"')
        outcome = await self.write(text)
        self.assertEqual(outcome.pending, (), 'секреты действуют сразу — не ждут перезапуска')
        for needle in ('new-0905', 'beta-1992', MASK, HAND):
            self.assertNotIn(needle, self.file())
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('api_token',)), (True, 'new-0905'))
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'beta', 'token')),
                         (True, 'beta-1992'))
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'alpha', 'token')),
                         (True, HAND), 'маска — не менять')
        cleared = (await self.text()).text.replace(f'token = "{MASK}"   # вписан', 'token = ""   # вписан')
        await self.write(cleared)
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'alpha', 'token')),
                         (False, None), '"" — стереть')

    async def test_mask_without_a_value_is_refused(self):
        before = self.file()
        text = (await self.text()).text.replace('api_token = ""', f'api_token = "{MASK}"')
        with self.assertRaises(SettingsTextError):
            await self.write(text)
        self.assertEqual(self.file(), before, 'файл не тронут')

    async def test_plain_change_is_still_pending(self):
        text = (await self.text()).text.replace('plain = "visible"', 'plain = "changed"')
        outcome = await self.write(text)
        self.assertEqual(outcome.pending, ('plain',))


class UpdateInPlaceTest(_SecretsCase):
    async def test_secret_key_goes_to_the_store(self):
        await self.ctx.kernel_update_module_settings_async({('', 'api_token'): 'via-update', ('', 'plain'): 'x'})
        self.assertNotIn('via-update', self.file())
        self.assertIn('plain = "x"', self.file())
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('api_token',)), (True, 'via-update'))
        await self.ctx.kernel_update_module_settings_async({('providers.alpha', 'token'): ''})
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('providers', 'alpha', 'token')),
                         (False, None))


class DottedSectionUpdateTest(_SecretsCase):
    async def test_plain_value_in_a_dotted_section_is_updated_in_place(self):
        """Замена по месту в секции с точкой (`[providers.alpha]`) — не секрет, обычное значение: правщик ядра понимает
        имя секции путём ключей."""
        await self.ctx.kernel_update_module_settings_async({('providers.alpha', 'url'): 'https://alpha2.invalid'})
        self.assertIn('url = "https://alpha2.invalid"', self.file())
        self.assertIn('[providers.beta]\nurl = "https://beta.invalid"', self.file(), 'соседняя секция цела')


class WatcherTest(_SecretsCase):
    """Вписанное руками на ходу забирает и наблюдатель настроек; в событие изменения секрет не попадает."""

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
        text = world.read_text(self.path)
        world.write_text(self.path, text.replace('api_token = ""', 'api_token = "typed-0905"'))
        self.assertTrue(await wait_until_async(lambda: 'typed-0905' not in world.read_text(self.path), 9))
        self.assertEqual(self.ctx.kernel_get_settings_secret_non_atomic(('api_token',)), (True, 'typed-0905'))
        for event in self.events:
            self.assertEqual(event.values.get('api_token'), '', 'в событии секрета нет')


class ChildWorldDoesNotHarvestTest(ModulesAsyncContractCase):
    """Мир-ребёнок секреты из файла не забирает: файл — общий с родителем (тот забрал при своей загрузке) или,
    у контейнера, только на чтение; копия настроек модуля — без секретов всё равно."""

    async def test_child_keeps_the_file_and_blanks_the_copy(self):
        from kernel.launch_config import LaunchConfiguration
        from tests.contract.kernel.process_rooms._support import ChannelsAsyncContractCase
        folder = writable_set_folder('settings_secrets')
        world.copy_tree(set_dir('settings_secrets'), folder, dirs_exist_ok=True)
        kernel, _up = ChannelsAsyncContractCase.make_channels_kernel(
            self, uplink='native', launch=LaunchConfiguration.parse(['--root_room=channel']),
            protected_settings_key_path=os.path.join(self.tmp_dir(), 'local.bin'))
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        path = os.path.join(folder, OWNER, 'settings.toml')
        self.assertIn(HAND, world.read_text(path), 'файл ребёнок не трогает')
        self.assertEqual(module_state(OWNER).CTX.kernel_get_module_settings_atomic()['providers']['alpha']['token'], '')
