# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов виртуальных дисков (арх §7, группы `vdisk` / `vdisk_global`): создать, писать и читать файлы обычными
файловыми тулами, перечень, сведения, изменить, удалить; отказы — имя, занятость, квота, чужой сорт; глобальные тулы —
только по прямому разрешению (мета).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import os

from tests.stand.files.test_tools_reading import ToolsCase


class DiskToolsTest(ToolsCase):
    async def test_create_use_list_info_modify_delete(self):
        created = await self.call('create_virtual_disk', name='/work', size='4MB', children_visible='false')
        self.assertIn('/work', created)
        self.assertIn('4 MB', created)
        await self.call('create_directory', path='/work/notes')
        await self.call('write_file', path='/work/notes/plan.txt', text='шаг 1\nшаг 2\n')
        self.assertIn('шаг 2', await self.call('read_file', path='/work/notes/plan.txt'))
        listed = await self.call('list_virtual_disks')
        self.assertIn('/work', listed)
        self.assertNotIn('Ъ:', listed, 'стартовый диск скрыт')
        info = await self.call('get_virtual_disk_info', name='/WORK')
        self.assertIn('4 MB', info)
        modified = await self.call('modify_virtual_disk', name='/work', params='visible=false, save_policy=on_delete')
        self.assertIn('visible=False', modified)
        self.assertIn('/work', await self.call('list_virtual_disks'), 'свой приватный — в списке всегда')
        self.assertIn('/work', await self.call('delete_virtual_disk', name='/work'))
        self.assertIn('/work', await self.call('get_virtual_disk_info', name='/work'))      # «диска нет»
        missing = await self.call('read_file', path='/work/notes/plan.txt')
        self.assertNotIn('шаг', missing)

    async def test_refusals(self):
        self.assertIn('quota', (await self.call('create_virtual_disk', name='/big', size='2GB',
                                                children_visible='false')).casefold().replace('квота', 'quota'))
        self.assertIn('Ъ:', await self.call('create_virtual_disk', name='Ъ:\\', size='2MB', children_visible='false'))
        self.assertIn('/', await self.call('create_virtual_disk', name='/', size='2MB', children_visible='false'))
        self.assertIn('size', (await self.call('create_virtual_disk', name='/x', size='много',
                                               children_visible='false')).replace('объём', 'size'))
        real = await self.call('create_virtual_disk', name='/tmp', size='2MB', children_visible='false')
        self.assertIn('/tmp', real, 'имя настоящей папки — отказ')
        shaded = await self.call('create_shading_virtual_disk', name='/tmp', size='2MB', children_visible='false')
        self.assertIn('/tmp', shaded)
        await self.call('delete_virtual_disk', name='/tmp')
        wrong = await self.call('delete_virtual_disk', name='Ъ:\\')
        self.assertIn('delete_global_disk', wrong)

    async def test_global_tools_need_direct_permission(self):
        tools = self.kernel.tools
        for name in ('create_global_disk', 'create_shading_global_disk', 'delete_global_disk', 'modify_global_disk'):
            info = tools.kernel_get_tool_info_atomic(name)
            self.assertIn(('only_direct_resolution', True), tuple(info.meta), name)
        created = await self.call('create_global_disk', name='shared', size='2MB')
        self.assertIn('shared', created)
        await self.call('write_file', path='shared:/a.txt', text='общий')
        self.assertIn('общий', await self.call('read_file', path='SHARED:\\a.txt'))
        self.assertIn('shared', await self.call('delete_global_disk', name='shared'))

    async def test_dump_and_mount_by_extension(self):
        """Решения владельца 23.10: формат образа — по расширению (.vhd, .img, иначе дамп), явный format сильнее;
        зашифрованный диск — образ только открытым (decrypt=true) или дамп ключом вызывающего."""
        await self.call('create_virtual_disk', name='/src', size='4MB', children_visible='false')
        await self.call('write_file', path='/src/a.txt', text='содержимое')
        refused = await self.call('dump_virtual_disk', name='/src', image_path=self.rel('plain.vhd'))
        self.assertIn('decrypt=true', refused, 'шифрованный диск: открытый образ — только явно')
        refused = await self.call('dump_virtual_disk', name='/src', image_path=self.rel('copy.dump'))
        self.assertIn('encryption_key', refused, 'дамп ключом диска потом не поднять — нужен свой ключ')
        saved = await self.call('dump_virtual_disk', name='/src', image_path=self.rel('plain.vhd'), decrypt='true')
        self.assertIn('vhd', saved)
        with open(os.path.join(self.workspace, self.rel('plain.vhd')), 'rb') as handle:
            self.assertEqual(handle.read()[-512:][:8], b'conectix', 'VHD-футер — Windows смонтирует сам')
        keyed = await self.call('dump_virtual_disk', name='/src', image_path=self.rel('copy.dump'),
                                encryption_key='секрет', compress='true')
        self.assertIn('vbdump', keyed)
        forced = await self.call('dump_virtual_disk', name='/src', image_path=self.rel('raw.bin'), decrypt='true',
                                 format='img')
        self.assertIn('img', forced)
        await self.call('delete_virtual_disk', name='/src')

        await self.call('mount_virtual_disk', image_path=self.rel('plain.vhd'), name='/fromvhd')
        self.assertIn('содержимое', await self.call('read_file', path='/fromvhd/a.txt'))
        wrong = await self.call('mount_virtual_disk', image_path=self.rel('copy.dump'), name='/fromdump',
                                encryption_key='не тот')
        self.assertIn('wrong key', wrong)
        self.assertNotIn("'v", wrong, 'имя тома в либе агенту не показывается')
        await self.call('delete_virtual_disk', name='/fromvhd')
        await self.call('mount_virtual_disk', image_path=self.rel('copy.dump'), name='/fromdump',
                        encryption_key='секрет')
        self.assertIn('содержимое', await self.call('read_file', path='/fromdump/a.txt'))
        await self.call('mount_virtual_disk', image_path=self.rel('raw.bin'), name='/fromimg')
        self.assertIn('содержимое', await self.call('read_file', path='/fromimg/a.txt'))

    async def test_save_on_delete_is_off_by_default(self):
        refused = await self.call('create_virtual_disk', name='/keep', size='2MB', children_visible='false',
                                  save_policy='on_delete', dump_path=self.rel('keep.img'))
        self.assertIn('dump_on_delete', refused)

    def settings(self, **changes):
        state = self.module_state
        state.SETTINGS = dataclasses.replace(state.SETTINGS, vdisks=dataclasses.replace(state.SETTINGS.vdisks, **changes))

    async def test_save_on_delete_within_limits(self):
        """Включено настройкой: удалённый диск сохраняется открытым образом по расширению dump_path; лимит дампов на
        агента в час исчерпан — диск всё равно удаляется, без файла."""
        self.settings(dump_on_delete=True, dump_per_agent_per_hour=1)
        for name, image in (('/one', 'one.img'), ('/two', 'two.img')):
            created = await self.call('create_virtual_disk', name=name, size='2MB', children_visible='false',
                                      save_policy='on_delete', dump_path=self.rel(image))
            self.assertIn(name, created)
            await self.call('write_file', path=f'{name}/a.txt', text=f'диск {name}')
            self.assertIn(name, await self.call('delete_virtual_disk', name=name))
        self.assertTrue(os.path.exists(os.path.join(self.workspace, self.rel('one.img'))))
        self.assertFalse(os.path.exists(os.path.join(self.workspace, self.rel('two.img'))), 'лимит: 1 в час')
        await self.call('mount_virtual_disk', image_path=self.rel('one.img'), name='/back')
        self.assertIn('диск /one', await self.call('read_file', path='/back/a.txt'))
