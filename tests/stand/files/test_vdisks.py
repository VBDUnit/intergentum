# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд виртуальных дисков (арх files §12 ветка 2, §13 стартовые диски, §16 жизнь): FAT32 в разделяемой памяти через
обычные акты `fs.*` — любой код системы видит том как путь; приватный диск чужому не виден (путь уходит дальше как
обычный); снос при выгрузке модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from kernel.acts import names as act_names
from tests._support.frames import as_module
from tests.stand.files._support import MODULE, FilesStandCase

READ = act_names.FS_FILE_READ_ACT_NAME
WRITE = act_names.FS_FILE_WRITE_ACT_NAME
APPEND = act_names.FS_FILE_APPEND_ACT_NAME
INFO = act_names.FS_FILE_INFO_ACT_NAME
EXISTS = act_names.FS_FILE_EXISTS_ACT_NAME
DELETE = act_names.FS_FILE_DELETE_ACT_NAME
RENAME = act_names.FS_FILE_RENAME_ACT_NAME
LIST = act_names.FS_DIR_LIST_ACT_NAME
MKDIR = act_names.FS_DIR_CREATE_ACT_NAME
RMDIR = act_names.FS_DIR_DELETE_ACT_NAME
BREAD = act_names.FS_BINARY_READ_ACT_NAME
PATCH = act_names.FS_BINARY_PATCH_ACT_NAME
SCAN = act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME


class VdiskStand(FilesStandCase):
    def vdisks(self):
        return importlib.import_module(f'modules.{MODULE}.vdisks')

    async def test_startup_disk_is_a_file_system_for_every_fs_act(self):
        async def scenario():
            act = self.act
            act(MKDIR).run('Ъ:\\proj\\src')
            act(WRITE).run('Ъ:\\proj\\src\\main.py', b'print(1)\n')
            act(APPEND).run('Ъ:/proj/src/main.py', b'print(2)\n')
            body = act(READ).run('ъ:/PROJ/src/MAIN.PY').value
            listed = sorted((entry.name, entry.is_dir) for entry in act(LIST).run('Ъ:\\proj').value)
            info = act(INFO).run('Ъ:\\proj\\src\\main.py').value
            window = act(BREAD).run('Ъ:\\proj\\src\\main.py', 6, 3).value
            act(PATCH).run('Ъ:\\proj\\src\\main.py', 6, b'7')
            hits = act(SCAN).run('Ъ:\\proj\\src\\main.py', b'print', 5).value
            act(RENAME).run('Ъ:\\proj\\src\\main.py', 'Ъ:\\proj\\app.py')
            moved = (act(EXISTS).run('Ъ:\\proj\\src\\main.py').value, act(EXISTS).run('Ъ:\\proj\\app.py').value)
            patched = act(READ).run('Ъ:\\proj\\app.py').value
            act(DELETE).run('Ъ:\\proj\\app.py')
            act(RMDIR).run('Ъ:\\proj', True)
            gone = act(EXISTS).run('Ъ:\\proj').value
            return body, listed, info, window, hits, moved, patched, gone

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        body, listed, info, window, hits, moved, patched, gone = value
        self.assertEqual(body, b'print(1)\nprint(2)\n', 'имена — без учёта регистра, дописывание — чтение + запись')
        self.assertEqual(listed, [('src', True)])
        self.assertEqual((info.size, info.is_file, info.is_dir), (18, True, False))
        self.assertEqual(window, b'1)\n')
        self.assertEqual(hits, [0, 9])
        self.assertEqual(moved, (False, True))
        self.assertEqual(patched, b'print(7)\nprint(2)\n')
        self.assertFalse(gone)

    async def test_private_disk_visibility(self):
        """Тул действует от имени своего агента: диск хозяина видят его тулы (даже без `children_visible`); чужой
        приватный диск для вызывающего не существует — путь уходит дальше как обычный."""
        vdisks = self.vdisks()
        stranger = self.agent(self.kernel, self.room_id)
        with as_module(MODULE):
            vdisks.create('/alien', 2 * 1024 * 1024, sort=vdisks.PRIVATE, owner=stranger, children_visible=True)
            vdisks.create('/mine', 2 * 1024 * 1024, sort=vdisks.PRIVATE, owner=self.root)

        async def scenario():
            self.act(WRITE).run('/mine/x.txt', b'own')
            return (self.act(EXISTS).run('/alien').value, vdisks.locate('/alien/x') is None,
                    self.act(READ).run('/mine/x.txt').value)

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, (False, True, b'own'))

    async def test_unload_removes_the_volumes(self):
        vdisks = self.vdisks()
        state = self.module_state
        self.assertEqual([volume.name for volume in state.VDISKS.values_snapshot()], ['Ъ:\\'])
        library = state.VDISKS.values_snapshot()[0].library
        await self.kernel.kernel_shutdown_async(0)
        import os
        self.assertFalse(any(library in name for name in os.listdir('/dev/shm')), 'сегмент тома снят')
        self.assertIsNotNone(vdisks)
