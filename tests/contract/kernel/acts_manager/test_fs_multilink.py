# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт изменения обычного файла по открытому дескриптору во встроенных актах fs."""
import os
import unittest

from kernel.acts.errors import ActRefusedError
from tests._support import world
from tests.contract.kernel.acts_manager._support import ActsAsyncContractCase, as_module


class MultilinkWrites(ActsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = self.tmp_dir()
        self.path = os.path.join(folder, 'draft.py')
        self.alias = os.path.join(folder, 'second.py')
        world.write_bytes(self.path, b'original')

    def assert_contents(self, expected):
        for path in (self.path, self.alias):
            self.assertEqual(world.read_bytes(path), expected)

    async def test_existing_names_through_sync_and_async_acts(self):
        kernel = self.make_acts_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        get = kernel.acts.kernel_get_act_atomic
        world.hard_link(self.path, self.alias)
        with as_module('reader'):
            for name, args in (
                ('fs.file.write', (b'',)), ('fs.binary.write', (b'data', True)),
                ('fs.file.append', (b'data',)), ('fs.binary.append', (b'data',)),
                ('fs.binary.patch', (1, b'data')),
                *(('fs.file.session.open', (mode,)) for mode in ('write', 'rw', 'append')),
            ):
                for suffix in ('', '_async'):
                    with self.subTest(act=name + suffix, args=args), self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                        act = get(name + suffix)
                        if suffix:
                            await act.run_async(self.path, *args)
                        else:
                            act.run(self.path, *args)
                    self.assert_contents(b'original')
            with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                await get('fs.binary.stream_write.begin').run_async(self.alias)
            self.assert_contents(b'original')
            with self.assertRaises(FileExistsError):
                get('fs.file.write').run(self.alias, b'', False)
            self.assertEqual(get('fs.file.read').run(self.alias).value, b'original')
            world.remove(self.alias)
            self.assertEqual(get('fs.file.write').run(self.path, b'').value, 0)
            self.assertEqual(world.read_bytes(self.path), b'')

    async def test_new_name_between_steps(self):
        kernel = self.make_acts_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('writer'):
            for mode in ('session', 'stream'):
                if mode == 'session':
                    token = get('fs.file.session.open').run(self.path, 'write').value
                    get('fs.file.session.write').run(token, b'first')
                else:
                    token = (await get('fs.binary.stream_write.begin').run_async(self.path)).value
                    await get('fs.binary.stream_write.next').run_async(token, b'first')
                world.hard_link(self.path, self.alias)
                self.assert_contents(b'first')
                if mode == 'session':
                    for size in (0, 20, None):
                        with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                            get('fs.file.session.truncate').run(token, size)
                    with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                        await get('fs.file.session.write_async').run_async(token, b'second')
                    get('fs.file.session.flush').run(token)
                    get('fs.file.session.close').run(token)
                else:
                    with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                        await get('fs.binary.stream_write.next').run_async(token, b'second')
                    await get('fs.binary.stream_write.finish').run_async(token)
                self.assert_contents(b'first')
                world.remove(self.alias)

    async def test_names_and_data_are_independent(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        third = self.path + '.third'
        world.hard_link(self.path, self.alias)
        world.hard_link(self.path, third)
        with as_module('writer'):
            with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                get('fs.file.append').run(third, b'x')
            get('fs.file.delete').run(third)
            get('fs.file.rename').run(self.alias, third)
            self.assertEqual(get('fs.binary.read_protected').run(third, 200).value['names'], 2)
            with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                get('fs.file.write').run(third, b'x')
            get('fs.file.delete').run(third)
            self.assertEqual(get('fs.file.append').run(self.path, b'x').value, 1)
        self.assertEqual(world.read_bytes(self.path), b'originalx')

    @unittest.skipUnless(world.OS_NAME == 'posix', 'удаление имени открытого файла требует POSIX')
    async def test_open_unlinked_file(self):
        get = self.make_acts_kernel().acts.kernel_get_act_atomic
        with as_module('writer'):
            token = get('fs.file.session.open').run(self.path, 'rw').value
            world.remove(self.path)
            self.assertEqual(get('fs.file.session.write').run(token, b'new').value, 3)
            get('fs.file.session.seek').run(token, 0)
            self.assertEqual(get('fs.file.session.read').run(token).value, b'newginal')
            get('fs.file.session.close').run(token)

    async def test_allowed_symbolic_link_uses_final_object(self):
        get = self.make_acts_kernel().acts.kernel_get_act_atomic
        shortcut = self.path + '.shortcut'
        try:
            world.symlink(self.path, shortcut)
        except OSError as error:
            self.skipTest(f'создание символической ссылки недоступно: {error}')
        with as_module('writer'):
            get('fs.file.write').run(shortcut, b'one')
            world.hard_link(self.path, self.alias)
            with self.assertRaisesRegex(ActRefusedError, 'жёстк'):
                get('fs.file.write').run(shortcut, b'two')
            self.assert_contents(b'one')

    @unittest.skipUnless(world.OS_NAME == 'posix', 'права доступа POSIX')
    async def test_write_only_file_and_append_after_seek(self):
        get = self.make_acts_kernel().acts.kernel_get_act_atomic
        world.chmod(self.path, 0o200)
        try:
            with as_module('writer'):
                get('fs.file.write').run(self.path, b'new')
                token = get('fs.file.session.open').run(self.path, 'append').value
                get('fs.file.session.seek').run(token, 0)
                get('fs.file.session.write').run(token, b'end')
                get('fs.file.session.close').run(token)
        finally:
            world.chmod(self.path, 0o600)
        self.assertEqual(world.read_bytes(self.path), b'newend')

    async def test_disabled_setting_preserves_write_through_either_name(self):
        kernel = self.make_acts_kernel(fs_deny_multilink_write=False)
        world.hard_link(self.path, self.alias)
        with as_module('writer'):
            kernel.acts.kernel_get_act_atomic('fs.file.write').run(self.alias, b'allowed')
        self.assert_contents(b'allowed')
