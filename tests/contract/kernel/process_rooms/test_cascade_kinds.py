# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §2.7, записка §9.2, §9.4 (1.15д, часть А): виды объектов канала для матрёшки — команда каскада и кадр
ребёнка (ядерные: их разбирает ядро в потоке читателя), горячая загрузка снимка (владельческий: его смысл — у
бутстрапа), поле снимка у заказа комнаты; раскладка — одна текущая версия, совместимости нет (п.32)."""
import asyncio

from kernel.channels.kinds import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, COHERENCE_AFTER_TIMEOUT,
                                   KERNEL_KINDS, LABEL_APPLY_SNAPSHOT, LABEL_CAPTURE_COMMAND, LABEL_CHILD_FRAME_OBJECT,
                                   LABEL_LAUNCH_PARAMS, OWNER_KINDS, REQUEST_ANY, REQUEST_FULL, ApplySnapshot,
                                   CaptureCommand, ChildFrame, LaunchParams)
from kernel.entities.activity import AgentActivityParams
from kernel.entities.identifiers import AgentActivityId, RoomId
from kernel.snapshots import BODIES_SKIP, FRAME_I, FRAME_P, LOAD_ADD, CaptureSettings, LoadParams, MergeRules
from tests.contract.kernel.process_rooms._support import DEADLINE, ChannelsAsyncContractCase, ChannelsContractCase, Peer


def _round_trip(peer, value):
    data, _holds = peer.protocol.encode_object(value)
    units = peer.protocol.decoder().feed(data)
    assert len(units) == 1, units
    return units[0].value, data


def _settings():
    return CaptureSettings(through=True, bodies=BODIES_SKIP, bodies_head=True, notifications=False,
                           processes='child_worlds', facts=('memory',))


def _apply():
    return ApplySnapshot(b'\x19\x92' * 8, (b'\x09', b'\x05'), {'0905': b'\x00' * 3, '1992': '/tmp/x.body'},
                         LoadParams(mode=LOAD_ADD, merge=MergeRules(added='skip'), untouched_globals=frozenset({'Hot'}),
                                    missing_body='corrupted'))


class CascadeKindsTest(ChannelsContractCase):
    def test_labels_and_sides(self):
        self.assertEqual((LABEL_CAPTURE_COMMAND, LABEL_CHILD_FRAME_OBJECT, LABEL_APPLY_SNAPSHOT), (0x0404, 0x0405, 0x0407))
        self.assertIn(CaptureCommand, KERNEL_KINDS)
        self.assertIn(ChildFrame, KERNEL_KINDS)
        self.assertIn(ApplySnapshot, OWNER_KINDS)
        self.assertNotIn(ApplySnapshot, KERNEL_KINDS)

    def test_capture_command_round_trips_every_action(self):
        kernel, _ = self.make_channels_kernel()
        peer = Peer(kernel, None)
        commands = (CaptureCommand('capture_1', ACTION_CREATE, settings=_settings()),
                    CaptureCommand('capture_1', ACTION_CAPTURE, request=REQUEST_FULL),
                    CaptureCommand('capture_1', ACTION_CAPTURE, request=REQUEST_ANY, coherence=COHERENCE_AFTER_TIMEOUT),
                    CaptureCommand('capture_1', ACTION_UPDATE, changes={'i_frame_interval': 9, 'facts_period': 0.5}),
                    CaptureCommand('capture_1', ACTION_RELEASE))
        for command in commands:
            back, _ = _round_trip(peer, command)
            self.assertEqual(back, command)
        back, _ = _round_trip(peer, commands[0])
        self.assertIsInstance(back.settings, CaptureSettings)
        self.assertEqual(back.settings.facts, ('memory',))

    def test_capture_command_is_checked_at_birth(self):
        with self.assertRaises(ValueError):
            CaptureCommand('capture_1', 'dance')
        with self.assertRaises(ValueError):
            CaptureCommand('capture_1', ACTION_CAPTURE)                        # запрос обязателен
        with self.assertRaises(ValueError):
            CaptureCommand('capture_1', ACTION_CAPTURE, request='partial')
        with self.assertRaises(TypeError):
            CaptureCommand('capture_1', ACTION_CREATE, settings={'through': True})
        with self.assertRaises(ValueError):
            CaptureCommand('capture_1', ACTION_CREATE)                         # настройки обязательны
        with self.assertRaises(TypeError):
            CaptureCommand('capture_1', ACTION_UPDATE, changes=[('i_frame_interval', 1)])
        with self.assertRaises(ValueError):
            CaptureCommand('', ACTION_RELEASE)

    def test_child_frame_round_trips_with_bytes_and_token(self):
        kernel, _ = self.make_channels_kernel()
        peer = Peer(kernel, None)
        for frame in (ChildFrame('capture_1', FRAME_I, 3, None, b'\x05\x09' * 1000, token=None),
                      ChildFrame('capture_1', FRAME_P, 4, 3, b'\x19\x92', token=b'\x00' * 16)):
            back, _ = _round_trip(peer, frame)
            self.assertEqual(back, frame)
            self.assertIs(type(back.data), bytes)
        with self.assertRaises(TypeError):
            ChildFrame('capture_1', FRAME_I, 1, None, 'не байты')
        with self.assertRaises(ValueError):
            ChildFrame('capture_1', 'X', 1, None, b'')
        with self.assertRaises(ValueError):
            ChildFrame('capture_1', FRAME_P, 2, None, b'')                    # у P есть база

    def test_apply_snapshot_round_trips_with_load_params_and_bodies(self):
        kernel, _ = self.make_channels_kernel()
        peer = Peer(kernel, None)
        payload = _apply()
        back, _ = _round_trip(peer, payload)
        self.assertEqual(back, payload)
        self.assertIsInstance(back.params, LoadParams)
        self.assertIsInstance(back.params.merge, MergeRules)
        self.assertEqual(back.params.untouched_globals, frozenset({'hot'}), 'имена глобальных — в нижнем регистре, как у LoadParams')
        with self.assertRaises(TypeError):
            ApplySnapshot('байты', (), None, LoadParams())
        with self.assertRaises(TypeError):
            ApplySnapshot(b'', [b''], None, LoadParams())
        with self.assertRaises(TypeError):
            ApplySnapshot(b'', (), {1: b''}, LoadParams())
        with self.assertRaises(TypeError):
            ApplySnapshot(b'', (), None, {'mode': 'replace'})

    def test_launch_params_carry_an_optional_snapshot(self):
        kernel, _ = self.make_channels_kernel()
        peer = Peer(kernel, None)
        plain = LaunchParams(RoomId.generate(), AgentActivityId.generate(), AgentActivityParams())
        self.assertIsNone(plain.snapshot)
        with_snapshot = LaunchParams(plain.room_id, plain.root_id, plain.request, snapshot=_apply())
        back, data = _round_trip(peer, with_snapshot)
        self.assertEqual(back.snapshot, with_snapshot.snapshot)
        self.assertEqual(back.room_id, plain.room_id)
        back_plain, _ = _round_trip(peer, plain)
        self.assertIsNone(back_plain.snapshot)
        record = peer.protocol.encode_object(plain)
        self.assertIsNotNone(record)
        with self.assertRaises(TypeError):
            LaunchParams(plain.room_id, plain.root_id, plain.request, snapshot=b'raw bytes')

    def test_launch_record_has_six_fields_and_one_version(self):
        from kernel.channels import kinds
        from kernel.serialization import kernel_deserialize_non_atomic
        kernel, _ = self.make_channels_kernel()
        peer = Peer(kernel, None)
        plain = LaunchParams(RoomId.generate(), AgentActivityId.generate(), AgentActivityParams())
        data, _ = peer.protocol.encode_object(plain)
        del data
        from kernel.serialization.structural import PackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL
        context = PackContext(PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL), kernel=kernel)
        record = context.pack_value_non_atomic(plain)
        self.assertEqual(record.label, LABEL_LAUNCH_PARAMS)
        self.assertEqual(len(record.fields), 6)
        self.assertEqual(record.fields[0], kinds.VERSION)


class CascadeKindsSplitTest(ChannelsAsyncContractCase):
    async def test_apply_snapshot_goes_to_the_owner_and_kernel_kinds_do_not(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        peer.send_object(_apply())
        peer.send_object(ChildFrame('capture_1', FRAME_I, 1, None, b'\x19'))
        peer.send_object(CaptureCommand('capture_1', ACTION_RELEASE))
        peer.send_object(_apply())                  # шлагбаум: владельцу дойдёт и второй, значит, ядерные уже разобраны
        got = await asyncio.wait_for(channel.pop_owner_object_async(), DEADLINE)
        self.assertIsInstance(got, ApplySnapshot)
        self.assertEqual(got, _apply())
        self.assertEqual(await asyncio.wait_for(channel.pop_owner_object_async(), DEADLINE), _apply())
        self.assertEqual(channel.owner_objects_pending(), 0, 'ядерные объекты каскада к владельцу не попадают')
        self.assertEqual(channel.messages_pending(), 0)
