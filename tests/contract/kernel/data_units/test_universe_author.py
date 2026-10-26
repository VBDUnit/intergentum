# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебный автор `universe` и дверь `kernel_add_universe_message_atomic` (канон v26.97: арх 010 §7, арх 040 §3.1;
решение архитектора 24.10; письмо сессии gui 26.10): автор выше любой активности и любого мира — для сообщений, у
которых нет и не может быть автора-активности (права, которые GUI без эмиттера выдаёт себе сама). Ставит его только
ядро этой дверью; модуль своим кодом автора `universe` не подставляет — обычные двери такое сообщение отвергают;
события и проверки — как у `kernel_add_message_atomic`."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, ServiceAuthor
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module

ADD_AFTER = 'after_kernel_add_universe_message_atomic'


def message(text='right'):
    return Message((TextChunk(text),))


class UniverseAuthorTest(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()
        self.acts = self.kernel.activities
        self.room_id, self.root = self.room(self.kernel)

    def test_value(self):
        self.assertEqual(ServiceAuthor.UNIVERSE.value, 'universe')
        self.assertEqual(ServiceAuthor('universe'), ServiceAuthor.UNIVERSE)

    def test_door_appends_with_universe_author(self):
        with as_module('gui'):
            plain = self.acts.kernel_add_message_atomic(self.root, message('first'))
            added = self.acts.kernel_add_universe_message_atomic(self.root, message())
        feed = self.acts.kernel_get_feed_messages_non_atomic(self.root)
        self.assertEqual([item.id for item in feed], [plain, added])
        self.assertIs(feed[-1].author, ServiceAuthor.UNIVERSE)
        self.assertIsNot(feed[0].author, ServiceAuthor.UNIVERSE)
        self.assertIsNotNone(feed[-1].time)

    def test_door_has_its_own_events(self):
        seen = []
        self.subscribe(self.kernel, ADD_AFTER, lambda payload: seen.append(payload.message.id), module='watcher')
        with as_module('gui'):
            added = self.acts.kernel_add_universe_message_atomic(self.root, message())
        self.assertEqual(seen, [added])

    def test_message_with_an_author_is_refused(self):
        given = Message((TextChunk('x'),), author=ServiceAuthor.STDIN)
        with as_module('gui'), self.assertRaises(ValueError):
            self.acts.kernel_add_universe_message_atomic(self.root, given)

    def test_modules_cannot_forge_the_author(self):
        forged = Message((TextChunk('x'),), author=ServiceAuthor.UNIVERSE)
        with as_module('gui'):
            for door, args in ((self.acts.kernel_add_message_atomic, (self.root, forged)),
                               (self.acts.kernel_insert_message_at_atomic, (self.root, 0, forged))):
                with self.subTest(door=door.__name__), self.assertRaises(PermissionError):
                    door(*args)
        self.assertEqual(self.acts.kernel_get_feed_messages_non_atomic(self.root), ())

    def test_kernel_pump_carries_the_author(self):
        """Перекачка ленты процессной комнаты — код ядра: сообщение ребёнка с автором `universe` ложится как есть."""
        carried = Message((TextChunk('x'),), author=ServiceAuthor.UNIVERSE)
        self.assertTrue(self.acts.kernel_add_message_if_absent_atomic(self.root, carried))
        self.assertIs(self.acts.kernel_get_feed_messages_non_atomic(self.root)[-1].author, ServiceAuthor.UNIVERSE)

    def test_module_cannot_forge_through_the_pump_door(self):
        forged = Message((TextChunk('x'),), author=ServiceAuthor.UNIVERSE)
        with as_module('gui'), self.assertRaises(PermissionError):
            self.acts.kernel_add_message_if_absent_atomic(self.root, forged)

    def test_context_door(self):
        from kernel.modules.context import CONTEXT_SHAPED_DOORS, KERNEL_ONLY_DOORS
        from kernel.modules.protocol import ModuleContextProtocol
        self.assertTrue(hasattr(ModuleContextProtocol, 'kernel_add_universe_message_atomic'))
        self.assertNotIn('kernel_add_universe_message_atomic', KERNEL_ONLY_DOORS | CONTEXT_SHAPED_DOORS)


class UniverseVetoTest(UnitsContractCase):
    def test_veto_refuses_and_leaves_the_feed_clean(self):
        from kernel.events import HandlerResult
        from kernel.events.errors import EventVetoedError
        kernel = self.make_units_kernel()
        _room_id, root = self.room(kernel)
        self.subscribe(kernel, 'before_kernel_add_universe_message_atomic',
                       lambda payload: HandlerResult.veto('нельзя'), module='guard')
        with as_module('gui'), self.assertRaises(EventVetoedError) as caught:
            kernel.activities.kernel_add_universe_message_atomic(root, message())
        self.assertIn('нельзя', str(caught.exception))
        self.assertEqual(kernel.activities.kernel_get_feed_messages_non_atomic(root), ())
