# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.28, п.32–33 (1.15д, часть А): оболочка процессной комнаты в кадре родителя несёт состояние; лента
комнаты в снимке — ровно одна копия (сквозной контекст с комнатой в выборке — без ленты, иначе — лента-зеркало);
запись «вложенный кадр» адресует комнату у родителя; совместимости форматов нет (одна версия раскладки)."""
from kernel.entities.activity import SHELL_ORDERED, ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from kernel.snapshots import records as fr
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, frame_records, world_view

#: Поля записи активности после вердикта п.33: прежние 16 плюс состояние оболочки.
ACTIVITY_FIELDS = 17


class RemoteShellInFrameTest(SnapshotsContractCase):
    def _parent(self):
        """Ядро с конфигурацией запуска: процессная комната создаётся оболочкой, тело (спавн) без цикла отложено."""
        launch = LaunchConfiguration.parse(['--root_room=channel'])
        kernel = self.make_snapshot_kernel(launch=launch)
        self.register(kernel, 'child_root', arguments=())
        return kernel

    def _remote_room(self, kernel):
        from tests.contract.kernel.snapshots._support import as_module
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def test_shell_rides_with_its_state_and_mirror_feed_when_the_context_is_not_through(self):
        kernel = self._parent()
        room_id = self._remote_room(kernel)
        self.add(kernel, room_id, 'в зеркало')
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(room.shell_state, SHELL_ORDERED, 'тела ещё нет — оболочка заказана')
        frame = self.context(kernel, notifications=False).capture_frame()
        record = self.activity_record(frame, room_id)
        self.assertEqual(len(record.fields), ACTIVITY_FIELDS)
        self.assertEqual(fr.activity_shell_state(record), SHELL_ORDERED)
        self.assertEqual(record.fields[15], 'process')
        feed = fr.activity_feed(record)
        self.assertIsNotNone(feed, 'контекст не сквозной — копия ленты у родителя одна, в оболочке')
        self.assertEqual(self.feed_texts(record), ['в зеркало'])
        unpacked = {r.fields[1]: r for r in self.unpacked(frame, fr.LABEL_ACTIVITY)}[room_id.value]
        self.assertEqual(len(unpacked.fields), ACTIVITY_FIELDS, 'сторона без ядра читает ту же раскладку')
        self.assertEqual(world_view(frame)[room_id.value][-1], SHELL_ORDERED, 'вид мира несёт состояние оболочки')

    def test_through_context_with_the_room_in_selection_sends_the_shell_without_a_feed(self):
        kernel = self._parent()
        room_id = self._remote_room(kernel)
        self.add(kernel, room_id, 'уедет вложенным кадром')
        frame = self.context(kernel, notifications=False, through=True).capture_frame()
        self.assertIsNone(fr.activity_feed(self.activity_record(frame, room_id)),
                          'сквозной контекст: копия ленты — во вложенном кадре ребёнка, у оболочки её нет')
        other_room, _ = self.room(kernel)
        narrow = self.context(kernel, notifications=False, through=True, rooms=(other_room,)).capture_frame()
        self.assertIsNone(self.activity_record(narrow, room_id), 'комната вне выборки в кадр не входит вовсе')

    def test_local_room_has_no_shell_state(self):
        kernel = self.make_snapshot_kernel()
        room_id, _root = self.room(kernel)
        self.assertIsNone(kernel.activities.kernel_get_activity_atomic(room_id).shell_state)
        frame = self.context(kernel, notifications=False).capture_frame()
        record = self.activity_record(frame, room_id)
        self.assertEqual(len(record.fields), ACTIVITY_FIELDS)
        self.assertIsNone(fr.activity_shell_state(record))
        self.assertIsNone(fr.activity_feed(record), 'у локальной комнаты лента едет у корневой, как прежде')


class ChildFrameRecordTest(SnapshotsContractCase):
    def test_child_frame_record_addresses_the_room_at_the_parent(self):
        record = fr.child_frame('room_x', 'I', 5, None, b'\x19\x92')
        self.assertEqual(record.label, fr.LABEL_CHILD_FRAME)
        self.assertEqual(record.fields, (fr.VERSION, 'room_x', 'I', 5, None, b'\x19\x92'))
        self.assertEqual(fr.child_frame_room(record), 'room_x')
        self.assertEqual(fr.child_frame_bytes(record), b'\x19\x92')
        row = {name: fields for name, _label, _where, fields in fr.RECORDS}['CHILD_FRAME']
        self.assertIn('id комнаты', row, 'реестр записей описывает адресацию по комнате')
        self.assertNotIn('идентичность мира', row, 'идентичность мира — в заголовке вложенного кадра, не здесь')

    def test_every_frame_record_has_one_current_version(self):
        import dataclasses
        from kernel.serialization.structural import StructureKind
        self.assertNotIn('older_versions', {field.name for field in dataclasses.fields(StructureKind)})
        self.assertEqual(frame_records.VERSION, 1)
