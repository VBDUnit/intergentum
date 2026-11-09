# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Недостающие папки пути при записи создаёт АКТ модуля файлов (ТЗ `TZ_files_one_door.md` §3, решение владельца
09.11): обёртка читает настройку `[write].create_parents`, тело создаёт папки (внешний мир). Поэтому папки получают
ВСЕ писатели — тулы модуля файлов, другие модули, песочницы скриптов, командная строка: все они пишут затенёнными
актами `fs.*`. Здесь акты зовутся напрямую, как их зовёт любой модуль.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import os
import shutil

from kernel.acts import names as act_names
from tests.stand.files._support import FilesStandCase

WRITE = act_names.FS_FILE_WRITE_ACT_NAME
APPEND = act_names.FS_FILE_APPEND_ACT_NAME
RENAME = act_names.FS_FILE_RENAME_ACT_NAME
EXISTS = act_names.FS_FILE_EXISTS_ACT_NAME
READ = act_names.FS_FILE_READ_ACT_NAME
RMDIR = act_names.FS_DIR_DELETE_ACT_NAME
BWRITE = act_names.FS_BINARY_WRITE_ACT_NAME
BAPPEND = act_names.FS_BINARY_APPEND_ACT_NAME
STREAM_BEGIN = act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME
STREAM_NEXT = act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME
STREAM_FINISH = act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME


class ParentsInActs(FilesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.base = os.path.join(self.workspace, 'parents_in_acts')
        shutil.rmtree(self.base, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.base, True)

    def switch(self, value):
        """Настройка модуля на время теста (оператор выключил автосоздание папок)."""
        state = self.module_state
        before = state.SETTINGS
        state.SETTINGS = dataclasses.replace(before, write=dataclasses.replace(before.write, create_parents=value))
        self.addCleanup(setattr, state, 'SETTINGS', before)

    async def test_every_writing_act_creates_missing_folders(self):
        cases = (
            (WRITE, False, ('a', 'b', 'w.txt'), (b'w',)),
            (act_names.async_twin(WRITE), True, ('c', 'd', 'w.txt'), (b'w',)),
            (APPEND, False, ('e', 'f', 'a.txt'), (b'a',)),
            (BWRITE, False, ('g', 'h', 'b.bin'), (b'\x00b',)),
            (act_names.async_twin(BWRITE), True, ('i', 'j', 'b.bin'), (b'\x00b',)),
            (act_names.async_twin(BAPPEND), True, ('k', 'l', 'b.bin'), (b'\x00a',)),
        )

        async def scenario():
            for name, asynchronous, parts, rest in cases:
                path = os.path.join(self.base, *parts)
                if asynchronous:
                    await self.act(name).run_async(path, *rest)
                else:
                    self.act(name).run(path, *rest)

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        for name, _asynchronous, parts, rest in cases:
            with open(os.path.join(self.base, *parts), 'rb') as stream:
                self.assertEqual(stream.read(), rest[0], name)

    async def test_stream_write_creates_missing_folders(self):
        path = os.path.join(self.base, 's', 't', 'stream.bin')

        async def scenario():
            talon = (await self.act(STREAM_BEGIN).run_async(path)).value
            await self.act(STREAM_NEXT).run_async(talon, b'one')
            await self.act(STREAM_FINISH).run_async(talon)

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        with open(path, 'rb') as stream:
            self.assertEqual(stream.read(), b'one')

    async def test_rename_creates_missing_folders_of_the_destination(self):
        source = os.path.join(self.base, 'src.txt')
        destination = os.path.join(self.base, 'm', 'n', 'dst.txt')

        async def scenario():
            self.act(WRITE).run(source, b'moved')
            self.act(RENAME).run(source, destination)

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertFalse(os.path.exists(source))
        with open(destination, 'rb') as stream:
            self.assertEqual(stream.read(), b'moved')

    async def test_switched_off_the_world_answers_as_is(self):
        self.switch(False)
        path = os.path.join(self.base, 'x', 'y', 'off.txt')

        async def scenario():
            self.act(WRITE).run(path, b'off')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, FileNotFoundError)
        self.assertFalse(os.path.exists(os.path.join(self.base, 'x')), 'папки не созданы')

    async def test_file_in_place_of_a_folder_is_an_error_with_the_path(self):
        blocker = os.path.join(self.base, 'blocker')
        os.makedirs(self.base)
        with open(blocker, 'wb') as stream:
            stream.write(b'file')

        async def scenario():
            self.act(WRITE).run(os.path.join(blocker, 'inner', 'w.txt'), b'w')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, OSError)
        self.assertIn('blocker', str(error))
        with open(blocker, 'rb') as stream:
            self.assertEqual(stream.read(), b'file', 'файл на месте папки не тронут')

    async def test_virtual_disk_write_creates_missing_folders(self):
        async def scenario():
            self.act(WRITE).run('Ъ:\\pa\\pb\\v.txt', b'vdisk')
            moved = self.act(WRITE).run('Ъ:\\pa\\src.txt', b'm')
            self.act(RENAME).run('Ъ:\\pa\\src.txt', 'Ъ:\\pc\\pd\\dst.txt')
            out = (self.act(READ).run('Ъ:/pa/pb/v.txt').value, self.act(READ).run('Ъ:/pc/pd/dst.txt').value)
            self.act(RMDIR).run('Ъ:\\pa', True)
            self.act(RMDIR).run('Ъ:\\pc', True)
            return out, moved

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value[0], (b'vdisk', b'm'))

    async def test_virtual_disk_switched_off(self):
        self.switch(False)

        async def scenario():
            self.act(WRITE).run('Ъ:\\qa\\qb\\v.txt', b'vdisk')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, FileNotFoundError)


if __name__ == '__main__':
    import unittest
    unittest.main()
