# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки модулей — хранилище и двери контекста (ТЗ `TZ_kernel_protected_settings` §2.2–§2.3, §3;
черновик архитектуры §2–§7): весь словарь модуля — сериализация 078, затем каскад шифров набора 1 в конверт
`settings.bin` в папке модуля; модуль видит только своё; синхронные двери — для мелочи, асинхронные — до общих
лимитов; запись — под межпроцессным замком, с поколениями; порча — восстановление из поколения или отказ, поверх
непрочитанного не пишется; сброс — удалить всё своё; главный ключ — файлом рядом с системой (этап без хранилища
ключей ОС)."""
import os

from kernel.modules.errors import (ProtectedSettingsCorruptedError, ProtectedSettingsKeyError,
                                   ProtectedSettingsLimitError)
from tests._support import world
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, set_dir, writable_set_folder)

OWNER = 'store_owner'
NEIGHBOUR = 'store_neighbour'
TOKEN = 'sk-1992-09-05-token'


class _StoreCase(ModulesAsyncContractCase):
    OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('protected_store')
        world.copy_tree(set_dir('protected_store'), self.folder, dirs_exist_ok=True)
        self.key_path = os.path.join(self.tmp_dir(), 'local.bin')
        self.kernel = self.make_modules_kernel(protected_settings_key_path=self.key_path, **self.OVERRIDES)
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.dirs = {name: self.kernel.modules.kernel_get_module_info_atomic(name).path for name in (OWNER, NEIGHBOUR)}
        for folder in self.dirs.values():
            for entry in world.listdir(folder):
                if entry.startswith('settings.bin') or entry == 'settings.lock':
                    world.remove(os.path.join(folder, entry))

    def ctx(self, name=OWNER):
        import sys
        return sys.modules[f'modules.{name}.state'].CTX

    def store_file(self, name=OWNER, suffix=''):
        return os.path.join(self.dirs[name], 'settings.bin' + suffix)

    def codes(self):
        return [item.code for item in self.kernel.notifications.ring_snapshot()]


class RoundTripTest(_StoreCase):
    async def test_sync_round_trip_and_listing(self):
        ctx = self.ctx()
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('providers', 'claude', 'token')), (False, None))
        ctx.kernel_set_protected_setting_non_atomic(('providers', 'claude', 'token'), TOKEN)
        ctx.kernel_set_protected_setting_non_atomic(('providers', 'local', 'token'), b'\x19\x92')
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('providers', 'claude', 'token')), (True, TOKEN))
        self.assertEqual(ctx.kernel_list_protected_settings_non_atomic(('providers',)), ('claude', 'local'))
        self.assertEqual(ctx.kernel_list_protected_settings_non_atomic(), ('providers',))
        self.assertIs(ctx.kernel_delete_protected_setting_non_atomic(('providers', 'local')), True)
        self.assertIs(ctx.kernel_delete_protected_setting_non_atomic(('providers', 'local')), False)
        self.assertEqual(ctx.kernel_list_protected_settings_non_atomic(('providers',)), ('claude',))

    async def test_async_round_trip_with_nesting(self):
        ctx = self.ctx()
        value = {'url': 'https://example.invalid', 'headers': {'x': '1'}, 'blob': bytes(range(256)) * 20}
        await ctx.kernel_set_protected_setting_async(('mcp', 'server'), value)
        self.assertEqual(await ctx.kernel_get_protected_setting_async(('mcp', 'server')), (True, value))
        self.assertEqual(await ctx.kernel_get_protected_setting_async(('mcp', 'server', 'headers', 'x')), (True, '1'))
        self.assertEqual(await ctx.kernel_list_protected_settings_async(('mcp', 'server')), ('blob', 'headers', 'url'))
        await ctx.kernel_set_protected_setting_async(('mcp', 'server'), 'replaced')
        self.assertEqual(await ctx.kernel_get_protected_setting_async(('mcp', 'server')), (True, 'replaced'),
                         'поддерево по пути заменяется целиком')
        self.assertIs(await ctx.kernel_delete_protected_setting_async(('mcp',)), True)

    async def test_nothing_in_clear_text(self):
        ctx = self.ctx()
        ctx.kernel_set_protected_setting_non_atomic(('very_visible_key_name',), TOKEN)
        raw = world.read_bytes(self.store_file())
        for needle in (TOKEN.encode(), b'very_visible_key_name', b'providers'):
            self.assertNotIn(needle, raw)

    async def test_modules_do_not_see_each_other(self):
        self.ctx(OWNER).kernel_set_protected_setting_non_atomic(('token',), 'owner')
        self.ctx(NEIGHBOUR).kernel_set_protected_setting_non_atomic(('token',), 'neighbour')
        self.assertEqual(self.ctx(OWNER).kernel_get_protected_setting_non_atomic(('token',)), (True, 'owner'))
        self.assertEqual(self.ctx(NEIGHBOUR).kernel_get_protected_setting_non_atomic(('token',)), (True, 'neighbour'))
        self.assertTrue(world.exists(self.store_file(OWNER)))
        self.assertTrue(world.exists(self.store_file(NEIGHBOUR)))

    async def test_bad_paths(self):
        ctx = self.ctx()
        for path in ((), ('',), 'token', ('a', 1), ['a']):
            with self.subTest(path=path), self.assertRaises((TypeError, ValueError)):
                ctx.kernel_set_protected_setting_non_atomic(path, 'x')


class LimitsTest(_StoreCase):
    OVERRIDES = {'protected_settings_max_depth': 3, 'protected_settings_max_keys': 5,
                 'protected_settings_max_name_chars': 8, 'protected_settings_max_file_bytes': 4096}

    async def test_sync_value_limits(self):
        ctx = self.ctx()
        ctx.kernel_set_protected_setting_non_atomic(('a',), 'x' * 256)
        ctx.kernel_set_protected_setting_non_atomic(('b',), b'x' * 1024)
        for value in ('x' * 257, b'x' * 1025, {'nested': 'no'}, 12):
            with self.subTest(value=type(value).__name__), self.assertRaises(ProtectedSettingsLimitError):
                ctx.kernel_set_protected_setting_non_atomic(('c',), value)
        await ctx.kernel_set_protected_setting_async(('c',), 'x' * 300)
        with self.assertRaises(ProtectedSettingsLimitError):
            ctx.kernel_get_protected_setting_non_atomic(('c',))
        self.assertEqual(await ctx.kernel_get_protected_setting_async(('c',)), (True, 'x' * 300))

    async def test_shape_limits(self):
        ctx = self.ctx()
        await ctx.kernel_set_protected_setting_async(('a', 'b', 'c'), 'deep enough')
        with self.assertRaises(ProtectedSettingsLimitError):
            await ctx.kernel_set_protected_setting_async(('a', 'b', 'c', 'd'), 'too deep')
        with self.assertRaises(ProtectedSettingsLimitError):
            await ctx.kernel_set_protected_setting_async(('a', 'b'), {'c': {'d': 'too deep'}})
        with self.assertRaises(ProtectedSettingsLimitError):
            await ctx.kernel_set_protected_setting_async(('toolongname',), 'x')
        with self.assertRaises(ProtectedSettingsLimitError):
            await ctx.kernel_set_protected_setting_async(('k',), {str(i): i for i in range(9)})
        with self.assertRaises(ProtectedSettingsLimitError):
            await ctx.kernel_set_protected_setting_async(('big',), b'x' * 5000)
        self.assertEqual(await ctx.kernel_get_protected_setting_async(('a', 'b', 'c')), (True, 'deep enough'),
                         'отказ ничего не записал')


class SyncFileLimitTest(_StoreCase):
    OVERRIDES = {'protected_settings_sync_file_bytes': 512}

    async def test_sync_door_refuses_big_file(self):
        ctx = self.ctx()
        await ctx.kernel_set_protected_setting_async(('big',), b'x' * 2048)
        with self.assertRaises(ProtectedSettingsLimitError) as caught:
            ctx.kernel_get_protected_setting_non_atomic(('small',))
        self.assertIn('_async', str(caught.exception))


class GenerationsTest(_StoreCase):
    OVERRIDES = {'protected_settings_generations': 3}

    async def test_generations_and_recovery(self):
        ctx = self.ctx()
        for index in range(6):
            ctx.kernel_set_protected_setting_non_atomic(('v',), str(index))
        self.assertEqual(sorted(name for name in world.listdir(self.dirs[OWNER]) if name.startswith('settings.bin')),
                         ['settings.bin', 'settings.bin.1', 'settings.bin.2', 'settings.bin.3'])
        broken = bytearray(world.read_bytes(self.store_file()))
        broken[-1] ^= 0xFF
        world.write_bytes(self.store_file(), bytes(broken))
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('v',)), (True, '4'), 'из свежего поколения')
        self.assertIn('modules.protected_settings_recovered', self.codes())
        ctx.kernel_set_protected_setting_non_atomic(('v',), '6')
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('v',)), (True, '6'), 'запись починила файл')

    async def test_all_broken_refuses_reads_and_writes(self):
        ctx = self.ctx()
        for index in range(3):
            ctx.kernel_set_protected_setting_non_atomic(('v',), str(index))
        for suffix in ('', '.1', '.2'):
            world.write_bytes(self.store_file(suffix=suffix), b'\x19\x92\x09\x05garbage' * 8)
        before = {suffix: world.read_bytes(self.store_file(suffix=suffix)) for suffix in ('', '.1', '.2')}
        with self.assertRaises(ProtectedSettingsCorruptedError):
            ctx.kernel_get_protected_setting_non_atomic(('v',))
        with self.assertRaises(ProtectedSettingsCorruptedError):
            ctx.kernel_set_protected_setting_non_atomic(('v',), 'overwrite')
        self.assertEqual({suffix: world.read_bytes(self.store_file(suffix=suffix)) for suffix in before}, before,
                         'поверх непрочитанного не пишется')
        self.assertIn('modules.protected_settings_corrupted', self.codes())


class ResetAndKeyTest(_StoreCase):
    async def test_reset(self):
        ctx = self.ctx()
        for index in range(3):
            ctx.kernel_set_protected_setting_non_atomic(('v',), str(index))
        self.assertIs(await ctx.kernel_reset_protected_settings_async(), True)
        self.assertFalse(any(name.startswith('settings.bin') for name in world.listdir(self.dirs[OWNER])))
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('v',)), (False, None))
        self.assertIs(await ctx.kernel_reset_protected_settings_async(), False)
        self.assertIn('modules.protected_settings_reset', self.codes())

    async def test_key_created_once(self):
        self.assertFalse(world.exists(self.key_path))
        self.ctx().kernel_set_protected_setting_non_atomic(('v',), '1')
        self.assertTrue(world.exists(self.key_path))
        key = world.read_bytes(self.key_path)
        self.ctx(NEIGHBOUR).kernel_set_protected_setting_non_atomic(('v',), '2')
        self.assertEqual(world.read_bytes(self.key_path), key, 'ключ один на машину')
        self.assertIn('modules.protected_settings_key_created', self.codes())

    async def test_lost_key_refuses_and_reset_recovers(self):
        ctx = self.ctx()
        ctx.kernel_set_protected_setting_non_atomic(('v',), '1')
        world.remove(self.key_path)
        with self.assertRaises(ProtectedSettingsKeyError):
            ctx.kernel_get_protected_setting_non_atomic(('v',))
        with self.assertRaises(ProtectedSettingsKeyError):
            ctx.kernel_set_protected_setting_non_atomic(('v',), '2')
        self.assertFalse(world.exists(self.key_path), 'новый ключ поверх живых файлов не создан')
        self.assertEqual(self.codes().count('modules.protected_settings_key_lost'), 1)
        self.assertIs(await ctx.kernel_reset_protected_settings_async(), True)
        ctx.kernel_set_protected_setting_non_atomic(('v',), '3')
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('v',)), (True, '3'))

    async def test_store_files_are_outside_the_module_hash(self):
        from kernel.lib import module_hash
        self.ctx().kernel_set_protected_setting_non_atomic(('v',), '1')
        names = ('settings.bin', 'settings.bin.1', 'settings.bin.tmp', 'settings.lock')
        for name in names:
            with self.subTest(file=name):
                for include in ((), ('*',), (name,)):
                    self.assertFalse(module_hash.select((name,), include, ()),
                                     f'{name} входит в перечень хеша модуля при правиле {include}')


class ConcurrencyTest(_StoreCase):
    """Запись — под замком записи (файловый замок ОС плюс поточный замок процесса): параллельные записи разных ключей
    одного модуля не теряют ни одной; читатель во время записей ни разу не видит «файла нет» или негодный файл."""

    THREADS = 9
    WRITES = 5

    async def test_parallel_writers_lose_nothing(self):
        from sync.signals import ManualResetEvent
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity
        ctx = self.ctx()
        ctx.kernel_set_protected_setting_non_atomic(('seed',), '1992')
        gate = ManualResetEvent('protected-gate')
        seen = []

        def writer(index):
            gate.wait(deadline_sanity())
            for step in range(self.WRITES):
                ctx.kernel_set_protected_setting_non_atomic((f'w{index}', f's{step}'), f'{index}.{step}')

        def reader():
            gate.wait(deadline_sanity())
            for _ in range(self.THREADS * self.WRITES):
                seen.append(ctx.kernel_get_protected_setting_non_atomic(('seed',)))
        handles = [spawn_thread(writer, sanity=deadline_sanity(), name=f'protected-writer-{index}', args=(index,))
                   for index in range(self.THREADS)]
        handles.append(spawn_thread(reader, sanity=deadline_sanity(), name='protected-reader'))
        gate.set()
        for handle in handles:
            await handle.result_async(deadline_sanity())
        for index in range(self.THREADS):
            for step in range(self.WRITES):
                self.assertEqual(ctx.kernel_get_protected_setting_non_atomic((f'w{index}', f's{step}')),
                                 (True, f'{index}.{step}'))
        self.assertEqual(set(seen), {(True, '1992')}, 'читатель видел только целую текущую версию')
        self.assertFalse([name for name in world.listdir(self.dirs[OWNER]) if name.endswith('.tmp')])


class KeyFileClosedTest(_StoreCase):
    async def test_public_fs_acts_refuse_the_key_file(self):
        from kernel.modules.errors import ProtectedSettingsFileError
        from tests.contract.kernel.modules_manager._support import as_module
        self.ctx().kernel_set_protected_setting_non_atomic(('v',), '1')
        get = self.kernel.acts.kernel_get_act_atomic
        for act, args in (('fs.file.read', (self.key_path,)), ('fs.file.delete', (self.key_path,)),
                          ('fs.file.write', (self.key_path, b'x')), ('fs.file.read', (self.key_path + '.lock',))):
            with self.subTest(act=act, path=args[0]), as_module('user'), self.assertRaises(ProtectedSettingsFileError):
                get(act).run(*args)
        self.assertTrue(world.exists(self.key_path))


class SecretServiceKeyTest(_StoreCase):
    """Linux: главный ключ — в Secret Service (настоящий `dbus-daemon` и поддельная служба), в файле ключа — только
    способ и имя элемента; элемент пропал — ключ потерян, новый поверх не создаётся."""

    async def asyncSetUp(self):
        import unittest
        from tests._support import fake_secret_service
        if not world.PLATFORM.startswith('linux') or not fake_secret_service.available():
            raise unittest.SkipTest('Secret Service — путь Linux; нужен dbus-daemon')
        self.bus = fake_secret_service.Bus()
        self.addCleanup(self.bus.close)
        self.service = fake_secret_service.FakeSecretService(self.bus)
        self.addCleanup(self.service.close)
        override = world.env_override('DBUS_SESSION_BUS_ADDRESS', self.bus.address)
        override.__enter__()
        self.addCleanup(override.__exit__, None, None, None)
        await super().asyncSetUp()

    async def test_key_lives_in_the_service(self):
        ctx = self.ctx()
        ctx.kernel_set_protected_setting_non_atomic(('v',), TOKEN)
        [(attributes, key)] = self.service.items.values()
        self.assertEqual(attributes['application'], 'settings-key')
        record = world.read_bytes(self.key_path)
        self.assertEqual(record[5], 3, 'способ — Secret Service')
        self.assertNotIn(key, record, 'ключа в файле нет')
        self.assertEqual(record[6:].decode('ascii'), attributes['id'])
        self.assertNotIn('modules.protected_settings_key_unprotected', self.codes())
        self.assertEqual(ctx.kernel_get_protected_setting_non_atomic(('v',)), (True, TOKEN))
        self.service.items.clear()
        with self.assertRaises(ProtectedSettingsKeyError):
            ctx.kernel_get_protected_setting_non_atomic(('v',))
        with self.assertRaises(ProtectedSettingsKeyError):
            ctx.kernel_set_protected_setting_non_atomic(('v',), 'again')
        self.assertEqual(world.read_bytes(self.key_path), record, 'новый ключ поверх не создан')


class UnprotectedFallbackTest(_StoreCase):
    async def test_no_keystore_falls_back_to_the_file_loudly(self):
        with world.env_override('DBUS_SESSION_BUS_ADDRESS', None), world.env_override('XDG_RUNTIME_DIR', None):
            self.ctx().kernel_set_protected_setting_non_atomic(('v',), '1')
        record = world.read_bytes(self.key_path)
        if world.PLATFORM.startswith('linux'):
            self.assertEqual(record[5], 0, 'способ — ключ как есть')
            self.assertEqual(self.codes().count('modules.protected_settings_key_unprotected'), 1)
        self.assertEqual(self.ctx().kernel_get_protected_setting_non_atomic(('v',)), (True, '1'))
