# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки на ходу (ТЗ `TZ_kernel_settings_live` К3; решение архитектора 21.10; ТЗ
`TZ_kernel_settings_storage_and_timers` §3.5): ядро следит за обоими файлами каждой цели — умолчаниями поставки и
текущим файлом в папке пользователя (его может ещё не быть), на изменение выпускает событие «настройки модуля X
изменены» и ничего не подменяет само — модуль решает, принять ли (дверь «принял»); копия ядра — «с чем модуль
работает». Секция `[tool_timeouts]` — ядра: таймауты тулов меняются без перезапуска.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import os

from kernel.events import FORM_SYNC
from kernel.launch_config import LaunchConfiguration
from kernel.modules import MODULE_SETTINGS_CHANGED
from tests._support import world
from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, module_state, set_dir,
                                                            writable_set_folder)

MODULE = 'settings_writable'
PERIOD_MS = 50


@dataclasses.dataclass
class Limits:
    max_items: int = 0
    ratio: float = 0.0
    label: str = ''
    tags: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Settings:
    limits: Limits = dataclasses.field(default_factory=Limits)


class LiveSettingsCase(ModulesAsyncContractCase):
    #: Период грубых часов ядра — такт наблюдателя настроек.
    PERIOD = PERIOD_MS

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), self.folder, dirs_exist_ok=True)
        self.settings_dir = self.tmp_dir()
        self.kernel_path = os.path.join(self.settings_dir, 'kernel', 'settings.toml')
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                               kernel_language='ru', kernel_clock_period_ms=self.PERIOD)
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.kernel.kernel_attach_event_loop_non_atomic()
        self.ctx = module_state(MODULE).CTX
        self.defaults_path = os.path.join(self.folder, MODULE, 'settings.toml')
        self.path = os.path.join(self.settings_dir, 'modules', MODULE, 'settings.toml')
        self.events = []
        with as_module('tester'):
            self.kernel.events.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, self.events.append, FORM_SYNC)

    def put(self, text, path=None):
        """Текущий файл руками (его ещё может не быть — и папки тоже)."""
        path = path or self.path
        world.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, text)

    def edit(self, old, new, path):
        text = world.read_text(path)
        self.assertIn(old, text)
        world.write_text(path, text.replace(old, new))

    async def changed(self, module=MODULE, count=1):
        self.assertTrue(await wait_until_async(lambda: len([e for e in self.events if e.module == module]) >= count))
        return [e for e in self.events if e.module == module][count - 1]


class WatchTest(LiveSettingsCase):
    async def test_hand_edit_raises_the_event_and_the_copy_stays(self):
        self.put('[limits]\nmax_items = 1992\n')
        event = await self.changed()
        self.assertEqual(event.values['limits']['max_items'], 1992)
        self.assertIn('limits.max_items', event.changed)
        self.assertNotIn('module', event.values, 'секции ядра в нагрузку не едут')
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3,
                         'ядро само копию не подменяет — модуль решает')

    async def test_accept_replaces_the_copy(self):
        self.put('[limits]\nmax_items = 905\n')
        event = await self.changed()
        self.ctx.kernel_accept_module_settings_atomic(event.values)
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 905)

    async def test_values_are_checked_by_the_module_schema(self):
        self.put('[limits]\nmax_items = 7\n')
        event = await self.changed()
        self.assertEqual(event.validated(Settings).limits.max_items, 7)

    async def test_defaults_edit_raises_the_event_too(self):
        """`git pull` поменял умолчания поставки — то же событие."""
        self.edit('max_items = 3', 'max_items = 31', self.defaults_path)
        event = await self.changed()
        self.assertEqual(event.values['limits']['max_items'], 31)

    async def test_door_write_raises_the_event_too(self):
        settings = await self.ctx.kernel_read_settings_async(MODULE)
        settings.set(('limits', 'max_items'), 19)
        await self.ctx.kernel_write_settings_async(settings)
        event = await self.changed()
        self.assertEqual(event.values['limits']['max_items'], 19)
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3,
                         'дверь записи пишет файл, принимает модуль')

    async def test_broken_toml_warns_without_an_event(self):
        self.put('[limits]\nmax_items = = 3\n')
        self.assertTrue(await wait_until_async(lambda: self.notifications(self.kernel, code='modules.settings_file_broken')))
        self.assertEqual(self.events, [])

    async def test_passport_in_the_current_file_warns_without_an_event(self):
        self.put('[module]\npriority = 5\n')
        self.assertTrue(await wait_until_async(
            lambda: self.notifications(self.kernel, code='modules.settings_passport_in_current')))
        self.assertEqual(self.events, [])

    async def test_passport_edit_in_the_defaults_warns_without_an_event(self):
        self.edit('name = "settings_writable"', 'name = "settings_writable"\npriority = 5', self.defaults_path)
        self.assertTrue(await wait_until_async(lambda: self.notifications(self.kernel, code='modules.settings_passport_changed')))
        self.assertEqual(self.events, [])


class ToolTimeoutsLiveTest(LiveSettingsCase):
    async def test_tool_timeout_changes_without_restart(self):
        async def body(**kwargs):
            return 'done'
        with as_module(MODULE):
            self.kernel.tools.kernel_register_tool_atomic('sleeper', body, {'ru': 'тул', 'en': 'tool'},
                                                          default_timeout=0)
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('sleeper').effective_timeout, 7)
        self.put('[tool_timeouts]\nsleeper = 92\n')
        self.assertTrue(await wait_until_async(
            lambda: self.kernel.tools.kernel_get_tool_info_atomic('sleeper').effective_timeout == 92))

    async def test_running_body_gets_the_new_timeout(self):
        """Решение архитектора 21.10: поднял таймаут — работающий вызов не падает по старому сроку."""
        import asyncio
        from kernel.entities.activity import ToolLaunchParams
        release = asyncio.Event()

        async def body(**kwargs):
            await release.wait()
            return 'done'
        with as_module(MODULE):
            self.kernel.tools.kernel_register_tool_atomic('sleeper', body, {'ru': 'тул', 'en': 'tool'},
                                                          default_timeout=0)
        _room, root = self.room(self.kernel)
        with as_module('tester'):
            activity_id = self.kernel.activities.kernel_create_tool_activity_atomic(root, ToolLaunchParams('sleeper'))
        self.addCleanup(release.set)

        def running_timeout():
            for item in self.kernel.tools.kernel_get_running_tools_atomic():
                if item.activity_id == activity_id:
                    return item.timeout
            return None
        self.assertTrue(await wait_until_async(lambda: running_timeout() == 7))
        self.put('[tool_timeouts]\nsleeper = 1992\n')
        self.assertTrue(await wait_until_async(lambda: running_timeout() == 1992))
        release.set()


class KernelFileTest(LiveSettingsCase):
    async def test_kernel_file_edit_applies_live_and_raises_the_event(self):
        self.put('debug = "off"\n', self.kernel_path)
        event = await self.changed('kernel')
        self.assertIn('debug', event.changed)
        self.assertEqual(self.kernel.settings.debug, 'off', 'класс live — применён сразу')

    async def test_kernel_restart_class_goes_to_pending(self):
        self.put('kernel_language = "en"\n', self.kernel_path)
        await self.changed('kernel')
        self.assertEqual(self.kernel.config.kernel_config_pending_atomic(), {'kernel_language': 'en'})


class DoorEventTest(LiveSettingsCase):
    """ТЗ §10 п.1 (решение архитектора 28.10, вопрос 1 (а)): событие изменения настроек выпускает сама дверь записи —
    сразу, не дожидаясь такта наблюдателя (часы здесь медленные: наблюдатель за тест не тикнет); значения те же —
    события нет; наблюдатель следом повтора не даёт."""

    #: Медленные часы: наблюдатель за тест не тикнет — событие может прийти только от двери.
    PERIOD = 60_000

    async def write(self, target, changes, **flags):
        with as_module('tester'):
            settings = await self.kernel.modules.kernel_read_settings_async(target)
            for path, value in changes.items():
                settings.set(path, value)
            return await self.kernel.modules.kernel_write_settings_async(settings, **flags)

    async def test_the_write_door_raises_the_event_at_once_and_only_on_a_real_change(self):
        await self.write(MODULE, {('limits', 'max_items'): 1992})
        mine = [e for e in self.events if e.module == MODULE]
        self.assertEqual(len(mine), 1, 'событие — от двери, до такта наблюдателя')
        self.assertEqual(mine[0].changed, ('limits.max_items',))
        self.assertEqual(mine[0].values['limits']['max_items'], 1992)
        await self.write(MODULE, {('limits', 'max_items'): 1992})
        self.assertEqual(len([e for e in self.events if e.module == MODULE]), 1, 'то же значение — события нет')

    async def test_the_watcher_after_the_door_stays_silent(self):
        await self.write(MODULE, {('limits', 'ratio'): 0.25})
        await self.kernel.modules._settings_file_changed_async(MODULE)      # как такт наблюдателя по этому файлу
        self.assertEqual(len([e for e in self.events if e.module == MODULE]), 1)

    async def test_kernel_target_raises_its_event_through_the_door(self):
        await self.write(None, {('kernel_language',): 'en'})
        kernel_events = [e for e in self.events if e.module != MODULE]
        self.assertEqual(len(kernel_events), 1)
        self.assertIn('kernel_language', kernel_events[0].changed)


class RebaseTest(LiveSettingsCase):
    """ТЗ §10 п.3 (вопрос 2): флаг `rebase` двери записи — встречная запись не отказ: изменения копии ложатся на
    свежие настройки."""

    async def test_stale_copy_is_refused_without_the_flag_and_rebased_with_it(self):
        from kernel.modules import SettingsChangedError
        modules = self.kernel.modules
        with as_module('tester'):
            stale = await modules.kernel_read_settings_async(MODULE)
            other = await modules.kernel_read_settings_async(MODULE)
            other.set(('limits', 'label'), 'other-0905')
            await modules.kernel_write_settings_async(other)
            stale.set(('limits', 'max_items'), 1992)
            with self.assertRaises(SettingsChangedError):
                await modules.kernel_write_settings_async(stale.copy())
            await modules.kernel_write_settings_async(stale, rebase=True)
            fresh = await modules.kernel_read_settings_async(MODULE)
        self.assertEqual((fresh.get(('limits', 'max_items')), fresh.get(('limits', 'label'))), (1992, 'other-0905'),
                         'обе записи на месте: своя легла поверх чужой')

    async def test_context_door_takes_the_flag(self):
        stale = await self.ctx.kernel_read_settings_async(MODULE)
        other = await self.ctx.kernel_read_settings_async(MODULE)
        other.set(('limits', 'label'), 'ctx-1992')
        await self.ctx.kernel_write_settings_async(other)
        stale.set(('limits', 'ratio'), 0.75)
        await self.ctx.kernel_write_settings_async(stale, rebase=True)
        fresh = await self.ctx.kernel_read_settings_async(MODULE)
        self.assertEqual((fresh.get(('limits', 'ratio')), fresh.get(('limits', 'label'))), (0.75, 'ctx-1992'))
