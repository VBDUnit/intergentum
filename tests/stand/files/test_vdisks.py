# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд виртуальных дисков (арх files §12 ветка 2, §13 стартовые диски, §16 жизнь): FAT32 в разделяемой памяти через
обычные акты `fs.*` — любой код системы видит том как путь; приватный диск чужому не виден (путь уходит дальше как
обычный); снос при выгрузке модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import types

from kernel.acts import names as act_names
from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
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

    def private(self, name, owner, children_visible):
        with as_module(MODULE):
            return self.vdisks().create(name, 2 * 1024 * 1024, sort=self.vdisks().PRIVATE, owner=owner,
                                        children_visible=children_visible)[0]

    def kill(self, activity_id):
        with as_module('tester'):
            self.kernel.activities.kernel_delete_activity_atomic(activity_id)

    def alive(self, volume):
        return self.module_state.VDISKS.contains(volume.mount)

    async def gone(self, volume):
        import os
        return await wait_until_async(lambda: not self.alive(volume) and not any(
            volume.library in name for name in os.listdir('/dev/shm')))

    async def test_descendant_outlives_the_owner_and_keeps_the_disk(self):
        """Решение владельца 23.10: держатели — хозяин и его потомки; потомок пережил хозяина — диск жив; ушёл
        последний держатель — диск снесён вместе с сегментом. Потомок, родившийся уже после создания, — тоже
        держатель."""
        owner = self.agent(self.kernel, self.room_id)
        early = self.tool(self.kernel, owner)
        volume = self.private('/kept', owner, True)
        late = self.tool(self.kernel, owner)
        self.assertEqual(self.module_state.VDISK_HOLDERS.try_get(volume.mount)[1].get(), {owner, early, late})
        self.kill(owner)
        self.kill(early)
        self.assertTrue(self.alive(volume), 'держит поздний потомок')
        self.kill(late)
        self.assertTrue(await self.gone(volume))

    async def test_without_children_visible_only_the_owner_holds(self):
        owner = self.agent(self.kernel, self.room_id)
        child = self.tool(self.kernel, owner)
        volume = self.private('/own', owner, False)
        self.kill(owner)
        self.assertTrue(await self.gone(volume), 'потомок диск не видит — и не держит')
        self.kill(child)

    async def test_nested_room_does_not_hold_and_owner_room_takes_all(self):
        """Вложенная комната диск не держит — её жильцы диск не видят (решение владельца 23.10); снос комнаты хозяина
        уносит все тома её жильцов — их смерти ядро не объявляет поштучно."""
        owner = self.agent(self.kernel, self.room_id)
        inner, _root = self.room(self.kernel, emitter=owner)
        volume = self.private('/nested', owner, True)
        self.assertEqual(self.module_state.VDISK_HOLDERS.try_get(volume.mount)[1].get(), {owner})
        self.kill(owner)
        self.assertTrue(await self.gone(volume), 'вложенная комната жива, но диск не держит')
        with as_module('tester'):
            self.kernel.activities.kernel_delete_room_long_atomic(inner)

        outer, _root = self.room(self.kernel, emitter=self.root)
        tenant = self.agent(self.kernel, outer)
        lodger = self.private('/lodger', tenant, True)
        with as_module('tester'):
            self.kernel.activities.kernel_delete_room_long_atomic(outer)
        self.assertTrue(await self.gone(lodger))

    async def test_unload_removes_the_volumes(self):
        vdisks = self.vdisks()
        state = self.module_state
        self.assertEqual([volume.name for volume in state.VDISKS.values_snapshot()], ['Ъ:\\'])
        library = state.VDISKS.values_snapshot()[0].library
        await self.kernel.kernel_shutdown_async(0)
        import os
        self.assertFalse(any(library in name for name in os.listdir('/dev/shm')), 'сегмент тома снят')
        self.assertIsNotNone(vdisks)


class VdiskSnapshotStand(FilesStandCase):
    """Диски в снимках мира (арх §4, решения владельца 23.10): параметры — всегда; содержимое — по `in_snapshot`
    (`per_context` — по политике тел контекста); тома крупнее 16 МБ — только параметры (временное решение до реформы
    ядра); P — только изменившиеся тома или ничего; загрузка заменяет том с тем же именем."""

    def make(self, name, size, in_snapshot):
        vdisks = importlib.import_module(f'modules.{MODULE}.vdisks')
        with as_module(MODULE):
            return vdisks.create(name, size, sort=vdisks.GLOBAL, in_snapshot=in_snapshot)[0]

    def put(self, path, data):
        with as_module('tester'):
            self.act(WRITE).run(path, data)

    def get(self, path):
        with as_module('tester'):
            return self.act(READ).run(path).value

    def context(self, bodies, limit=None):
        from kernel.snapshots.settings import CaptureSettings
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(
                CaptureSettings(bodies=bodies, bodies_limit=limit))
        self.addCleanup(self.release, context)
        return context

    def release(self, context):
        with as_module('tester'):
            self.kernel.snapshots.kernel_release_capture_context_atomic(context)

    @staticmethod
    def state(frame):
        from kernel.snapshots import records
        found = [record.fields[3] for record in frame.records
                 if record.label == records.LABEL_MODULE_STATE and record.fields[1] == MODULE]
        return found[0] if found else None

    async def test_content_by_in_snapshot_and_policy(self):
        mb = 1024 * 1024
        self.make('/yes', 2 * mb, 'yes')
        self.make('/ctx', 2 * mb, 'per_context')
        self.make('/no', 2 * mb, 'no')
        self.make('/big', 32 * mb, 'yes')
        embed = self.context('embed').capture_frame()
        skip = self.context('skip').capture_frame()
        self.addCleanup(embed.release)
        self.addCleanup(skip.release)
        mounts = {params['mount'] for params in self.state(embed)['volumes']}
        self.assertTrue({'/yes', '/ctx', '/no', '/big'} <= mounts, 'параметры — у всех томов')
        self.assertEqual(set(self.state(embed)['images']), {'/yes', '/ctx'}, 'крупнее 16 МБ — без содержимого')
        self.assertEqual(set(self.state(skip)['images']), {'/yes'}, 'skip — per_context без содержимого')
        fits = self.context('limit', 4 * mb).capture_frame()
        small = self.context('limit', mb).capture_frame()
        self.addCleanup(fits.release)
        self.addCleanup(small.release)
        self.assertEqual(set(self.state(fits)['images']), {'/yes', '/ctx'}, 'limit — влезает в лимит контекста')
        self.assertEqual(set(self.state(small)['images']), {'/yes'}, 'limit — не влезает')

    async def test_p_frames_and_load_replace(self):
        self.make('/disk', 2 * 1024 * 1024, 'yes')
        self.put('/disk/a.txt', b'one')
        context = self.context('embed')
        i_frame = context.capture_frame()
        quiet = context.capture_frame()
        self.assertIsNone(self.state(quiet), 'ничего не менялось — записи модуля нет')
        self.put('/disk/a.txt', b'two')
        p_frame = context.capture_frame()
        self.assertEqual(set(self.state(p_frame)['images']), {'/disk'})
        self.put('/disk/a.txt', b'three')
        for frame in (i_frame, quiet, p_frame):
            self.addCleanup(frame.release)
        from kernel.snapshots.settings import LoadParams
        with as_module('tester'):
            materialized = await self.kernel.snapshots.kernel_materialize_snapshot_async(
                i_frame, (quiet, p_frame), None, LoadParams())
            self.kernel.snapshots.kernel_set_snapshot_long_atomic(materialized, LoadParams())
        self.assertTrue(await wait_until_async(lambda: self.module_state.VDISK_RESTORE.get() is None and
                                               self.module_state.VDISKS.contains('/disk')))
        self.assertTrue(await wait_until_async(lambda: self.get('/disk/a.txt') == b'two'),
                        'том заменён содержимым снимка (I + P)')


class VdiskRestoreFailureStand(VdiskSnapshotStand):
    """Находка 30.10 (Windows, «Вернуться сюда» рекордера): снос живого тома при подъёме тома из снимка упал
    `PermissionError` — и вылетел из обработчика `snapshot_loaded_atomic` исключением. Отказ по тому — ERROR
    `files.vdisk_restore_failed` по этому тому, обработчик живёт, остальные тома поднимаются."""

    async def test_a_failed_delete_of_the_live_volume_is_a_restore_failure(self):
        volume = self.make('/disk', 2 * 1024 * 1024, 'yes')
        frame = self.context('embed').capture_frame()
        self.addCleanup(frame.release)
        vdisks = importlib.import_module(f'modules.{MODULE}.vdisks')
        original = vdisks.delete

        def refuse(volume):
            raise PermissionError(13, 'файл занят другим процессом', 'disk.meta.lock')
        vdisks.delete = refuse
        self.addCleanup(setattr, vdisks, 'delete', original)
        from kernel.snapshots.settings import LoadParams
        with as_module('tester'):
            materialized = await self.kernel.snapshots.kernel_materialize_snapshot_async(frame, (), None, LoadParams())
            self.kernel.snapshots.kernel_set_snapshot_long_atomic(materialized, LoadParams())
        self.assertTrue(await wait_until_async(lambda: self.module_state.VDISK_RESTORE.get() is None))
        self.assertTrue(await wait_until_async(lambda: self.notifications(self.kernel, 'files.vdisk_restore_failed')))
        failed = {n.payload['disk']: n.payload['reason']
                  for n in self.notifications(self.kernel, 'files.vdisk_restore_failed')}
        self.assertIn(volume.name, failed, 'отказ — по каждому тому, который не удалось снести')
        self.assertIn('PermissionError', failed[volume.name])
        self.assertFalse(self.notifications(self.kernel, 'errors.reported'), 'исключение не вылетело из обработчика')


class VdiskLockFileStand(FilesStandCase):
    """Файл замков тома закрывается вместе с замком (находка 30.10: дескриптор не закрывался — на Windows файл занят,
    удалить его нельзя, `WinError 32`)."""

    async def test_close_releases_the_lock_file_and_discard_removes_it(self):
        from sync.os_world import os_world
        from sync.shared_memory import LockFile
        host = importlib.import_module(f'modules.{MODULE}.acts.vdisk_host')
        lock = host._RWLock(f'lockfile_{os.getpid()}', os_world())
        path = os.path.abspath(host._lock_path(f'lockfile_{os.getpid()}'))
        self.assertIn(path, LockFile._registry)
        lock.close()
        self.assertNotIn(path, LockFile._registry, 'дескриптор файла замков закрыт')
        lock.discard()
        self.assertFalse(os.path.exists(path))


class VdiskSharingStand(FilesStandCase):
    """Глобальные диски общие для всех процессов (решения владельца 23.10): хозяин всех глобальных — головной процесс;
    создать, изменить, снести, обеспечить, перечислить — запросом к нему охватом «корень» (здесь головной — сам стенд,
    запрос исполняется у себя); остальные процессы подключаются по ручке и ключу. Второй процесс изображён: волна
    «пришла сверху» с ручкой тома, созданного либой прямо в тесте (тот же сегмент памяти машины)."""

    def shared(self):
        return importlib.import_module(f'modules.{MODULE}.vdisk_shared')

    def waves(self):
        seen = []
        self.subscribe(self.kernel, 'broadcast_arrived_atomic', lambda payload: seen.append(payload), module='waves')
        return seen

    async def test_head_creates_ensures_announces_and_lists(self):
        seen = self.waves()
        shared = self.shared()
        with as_module(MODULE):
            volume = await shared.create(name='/pub', size=2 * 1024 * 1024)
        self.assertFalse(volume.remote, 'головной процесс — хозяин: том его, не подключение')
        created = [wave.payload for wave in seen if wave.kind == 'files.vdisk_created']
        self.assertEqual([offer['mount'] for offer in created], ['/pub'])
        self.assertEqual(created[0]['handle']['name'], volume.library)
        self.assertEqual(len(created[0]['key']), 32, 'шифрованный диск — ключ в предложении')
        with as_module(MODULE):
            again = await shared.ensure(name='/pub', size=4 * 1024 * 1024)
            with self.assertRaises(FileExistsError):
                await shared.create(name='/pub', size=2 * 1024 * 1024)
            mounts = {offer['mount'] for offer in await shared.ask('list')}
        self.assertIs(again, volume, 'есть — не создаётся, тот же том')
        self.assertEqual(mounts, {'/pub', 'ъ:'}, 'стартовый диск — тоже глобальный, у головного')
        self.assertIn('/pub', await self.call('modify_global_disk', name='/pub', params='visible=false'))
        self.assertFalse(self.module_state.VDISKS.try_get('/pub')[1].visible)
        self.assertIn('/pub', await self.call('delete_global_disk', name='/pub'))
        self.assertFalse(self.module_state.VDISKS.contains('/pub'))
        self.assertIn({'mount': '/pub', 'library': volume.library},
                      [wave.payload for wave in seen if wave.kind == 'files.vdisk_deleted'])

    async def test_head_disk_is_attached_used_modified_and_detached_elsewhere(self):
        from modules.files.acts import vdisk_host
        from modules.files.lib.vbdisk import DiskConfig, VirtualDisk
        vdisk_host.install()
        foreign = VirtualDisk.create(DiskConfig(size_bytes=2 * 1024 * 1024, name='foreigntest'))
        self.addCleanup(foreign.destroy)
        foreign.format_fs(label='FOREIGN')
        offer = {'name': '/far', 'mount': '/far', 'library': 'foreigntest', 'visible': True, 'encryption': 'on',
                 'shading': False, 'handle': foreign.handle.to_dict(), 'key': foreign.export_key()}

        async def wave(kind, payload):
            with as_module(MODULE):
                await self.shared().on_wave(types.SimpleNamespace(kind=kind, payload=payload, source='uplink'))
        await wave('files.vdisk_created', offer)
        self.assertTrue(self.module_state.VDISKS.try_get('/far')[1].remote)
        with as_module('tester'):
            self.act(WRITE).run('/far/hello.txt', b'from here')
        self.assertEqual(foreign.fs.read_file('/HELLO.TXT'), b'from here', 'тот же сегмент памяти')
        await wave('files.vdisk_created', dict(offer, library='otherlib'))
        self.assertEqual(self.module_state.VDISKS.try_get('/far')[1].library, 'foreigntest', 'занятое имя — мимо')
        await wave('files.vdisk_modified', {'mount': '/far', 'library': 'foreigntest', 'changes': {'visible': False}})
        self.assertFalse(self.module_state.VDISKS.try_get('/far')[1].visible)
        await wave('files.vdisk_deleted', {'mount': '/far', 'library': 'foreigntest'})
        self.assertFalse(self.module_state.VDISKS.contains('/far'))
        self.assertEqual(foreign.fs.read_file('/HELLO.TXT'), b'from here', 'отцепился — диск хозяина цел')
