# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.8 (X-09, X-10; вердикт 2.11): идентичность мира — тип `WorldIdentity` внутри и текст на проводе.
Одно представление вместо трёх (кортеж в объектах, список в нагрузке лока, кортеж «по рукам» у приёма); у канала мира
— типизированный `room_id` вместо разбора текста источника."""
from kernel.channels.kinds import WorldIdentity, WorldRequest, check_world_identity, SCOPE_WORLD
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import (RECIPIENT_PROCESS_WITHOUT_KERNEL, DetachedUnpackContext, PackContext,
                                             PackModes)
from tests.contract.kernel.process_rooms.requests._support import RequestsContractCase

SAMPLE = ('fm_seg_1992', 905, 19920905, 92)


class WorldIdentityTest(RequestsContractCase):
    def test_text_round_trip_and_tuple_equality(self):
        identity = WorldIdentity(*SAMPLE)
        self.assertEqual(identity, SAMPLE, 'сравнение с кортежем частей — по частям')
        self.assertEqual(WorldIdentity.parse(identity.text), identity)
        self.assertEqual((identity.segment, identity.root_pid, identity.root_token, identity.pid), SAMPLE)
        slashed = WorldIdentity('seg/with/slash', 1, 2, 3)
        self.assertEqual(WorldIdentity.parse(slashed.text), slashed, 'разбор с конца: косая в имени сегмента цела')

    def test_check_normalizes_every_form_into_the_type(self):
        identity = WorldIdentity(*SAMPLE)
        for form in (identity, SAMPLE, list(SAMPLE), identity.text):
            with self.subTest(form=form):
                checked = check_world_identity(form, 'проба')
                self.assertIs(type(checked), WorldIdentity)
                self.assertEqual(checked, identity)
        for bad in ('', 'a/b', 'seg/x/1/2', (), ('seg', 1), ('seg', True, 1, 2), 1992):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    check_world_identity(bad, 'проба')

    def test_request_carries_identities_as_text_on_the_wire(self):
        request = WorldRequest(b'\x19' * 16, SAMPLE, SCOPE_WORLD, list(SAMPLE), 'проба', {'k': 9}, 5.0)
        self.assertIs(type(request.initiator), WorldIdentity)
        context = PackContext(PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL))
        packed = context.pack_value_non_atomic(request)
        context.finish_non_atomic()
        self.assertEqual(packed.fields[2], WorldIdentity(*SAMPLE).text, 'инициатор в записи — текст')
        self.assertEqual(packed.fields[4], WorldIdentity(*SAMPLE).text, 'адресат в записи — текст')
        (block,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        back = DetachedUnpackContext().unpack_value_non_atomic(block)
        self.assertEqual((back.initiator, back.target), (request.initiator, request.target))
        self.assertIs(type(back.target), WorldIdentity)
