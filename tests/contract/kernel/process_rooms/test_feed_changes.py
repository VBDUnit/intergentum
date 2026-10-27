# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15и, пакет А (вердикты к §4 и к развилкам пакета): зеркало ленты — второй уровень канала.

Добавления в конец остаются первым уровнем (`MESSAGE_ADDED_EVENTS`); всё прочее, что меняет ленту или сообщение, —
кортеж `MESSAGE_CHANGED_EVENTS`, а нагрузки его событий разбирает один помощник `feed_changes` в изменения
`FeedChange`: правка (конечный вид сообщения), удаление (id), вставка с якорем по id (сообщение, после которого
вставлено; `None` — в начало). «Заменить или добавить» делится по исходу: добавление — первым уровнем, замена —
правкой. Пачечная замена — удаления по id (событие «после» несёт удалённые id) и вставки цепочкой якорей.

Применение у получателя — дверь `kernel_apply_feed_change_atomic`: правка того, чего нет, — WARNING и мимо;
удаление того, чего нет, — тишина (идемпотентно); вставка уже лежащего — мимо (сверка по id); якоря нет — в конец с
WARNING. Только лента главной комнаты процесса (или её корневой) либо оболочки удалённой комнаты."""
import asyncio

from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS, added_messages, feed_changes
from kernel.activities import manager as activities_manager
from kernel.activities.errors import ActivityParamsError
from kernel.activities.model import FEED_EDITED, FEED_INSERTED, FEED_REMOVED, FeedChange
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.message import Message
from kernel.events import FORM_SYNC
from kernel.launch_config import LaunchConfiguration
from kernel.transport import KIND_OBJECT
from tests.contract.kernel.process_rooms._support import (ChannelsAsyncContractCase, ChannelsContractCase, Peer,
                                                          as_module, text, wait_until_async)
from tests.contract.kernel.process_rooms.test_downstream_pump import _LoopPumpMixin
from tests.contract.kernel.tools_manager._support import A

#: Операции менеджера активностей, которые ленту не меняют (создание и удаление активностей) или меняют её целиком
#: снимком (замена зеркала: её применил собеседник, наружу она не едет — вердикт к п.6 обсуждения ТЗ).
NOT_FEED_CHANGES = frozenset(('kernel_create_agent_activity_atomic', 'kernel_create_tool_activity_atomic',
                              'kernel_create_tool_room_atomic', 'kernel_create_agent_room_atomic',
                              'kernel_create_launched_room_atomic', 'kernel_delete_activity_atomic',
                              'kernel_delete_room_long_atomic', 'kernel_replace_mirror_feed_atomic',
                              # Двери метасловарей вне ленты (пакет В): мета активности и сообщения вне ленты ленту не
                              # меняют. Мета чанка — меняет (каждое сообщение лент, где он лежит), она в кортеже.
                              'kernel_change_activity_meta_atomic', 'kernel_change_free_message_meta_atomic'))
APPENDING = frozenset(('kernel_add_message_atomic', 'kernel_add_message_if_absent_atomic',
                       'kernel_add_multi_messages_atomic', 'kernel_replace_or_add_message_atomic',
                       'kernel_cas_add_message_atomic', 'kernel_add_universe_message_atomic'))


def _declared_pairs():
    """Пары событий, объявленные модулем менеджера активностей: операция → имя события «после»."""
    out = {}
    for value in vars(activities_manager).values():
        if isinstance(value, tuple) and len(value) == 2 and all(isinstance(v, str) for v in value) \
                and value[1].startswith('after_kernel_'):
            out[value[1][len('after_'):]] = value[1]
    return out


class FeedEventTuplesTest(ChannelsContractCase):
    def test_changed_events_cover_every_feed_mutation_except_appends_and_the_mirror_replacement(self):
        pairs = _declared_pairs()
        self.assertTrue(NOT_FEED_CHANGES <= set(pairs) and APPENDING <= set(pairs), 'перечни теста — по объявлениям')
        changing = {after for operation, after in pairs.items() if operation not in NOT_FEED_CHANGES | APPENDING}
        changing.add(pairs['kernel_replace_or_add_message_atomic'])    # ветка замены — правка
        self.assertEqual(set(MESSAGE_CHANGED_EVENTS), changing)
        self.assertEqual(len(set(MESSAGE_CHANGED_EVENTS)), len(MESSAGE_CHANGED_EVENTS))
        self.assertEqual(set(MESSAGE_ADDED_EVENTS), {pairs[operation] for operation in APPENDING},
                         'первым уровнем — только добавления в конец; вставки в середину — вторым, с якорем')


class _FeedMixin:
    def _parent(self):
        kernel, _ = self.make_channels_kernel(launch=LaunchConfiguration.parse(['--root_room=channel']))
        self.register(kernel, 'child_root', arguments=(A('x', optional=True),))
        return kernel

    def _shell(self, kernel):
        """Оболочка удалённой комнаты в плане — лента-зеркало, в которую дверь применения вправе писать."""
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def _captured(self, kernel):
        """Синхронный подписчик на все события изменения: список `(activity_id, FeedChange)` по порядку."""
        seen = []

        def handler(payload):
            seen.extend(feed_changes(payload))
            return None
        with as_module('tester'):
            for name in MESSAGE_CHANGED_EVENTS:
                kernel.events.kernel_subscribe_atomic(name, handler, FORM_SYNC)
        return seen

    @staticmethod
    def _ids(kernel, activity_id):
        return [message.id for message in kernel.activities.kernel_get_feed_messages_non_atomic(activity_id)]


class FeedChangesOfPayloadsTest(_FeedMixin, ChannelsContractCase):
    def test_each_kind_of_change_is_read_from_its_event(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        seen = self._captured(kernel)
        activities = kernel.activities
        one, two = text('один'), text('два')
        with as_module('tester'):
            activities.kernel_add_message_atomic(shell, one)
            activities.kernel_add_message_atomic(shell, two)
            activities.kernel_replace_or_add_message_atomic(shell, one.id, text('один, правка'))
            activities.kernel_append_chunk_atomic(shell, two.id, TextChunk(' и ещё'))
            inserted = text('между')
            activities.kernel_insert_message_after_atomic(shell, one.id, inserted)
            first = text('в начало')
            activities.kernel_insert_message_at_atomic(shell, 0, first)
            activities.kernel_remove_message_atomic(shell, two.id)
        kinds = [(change.kind, change.message_id, change.anchor_id) for _activity, change in seen]
        self.assertEqual(kinds, [(FEED_EDITED, one.id, None), (FEED_EDITED, two.id, None),
                                 (FEED_INSERTED, inserted.id, one.id), (FEED_INSERTED, first.id, None),
                                 (FEED_REMOVED, two.id, None)])
        self.assertTrue(all(activity == shell for activity, _change in seen))
        edited = seen[0][1].message
        self.assertEqual(edited.id, one.id, 'правка несёт живое сообщение ленты — конечный вид уложит писатель')

    def test_replace_or_add_splits_by_outcome(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        seen = self._captured(kernel)
        added = []

        def on_added(payload):
            added.extend(added_messages(payload))
            return None
        fresh, again = text('впервые'), text('замена')
        with as_module('tester'):
            for name in MESSAGE_ADDED_EVENTS:
                kernel.events.kernel_subscribe_atomic(name, on_added, FORM_SYNC)
            kernel.activities.kernel_replace_or_add_message_atomic(shell, None, fresh)
            kernel.activities.kernel_replace_or_add_message_atomic(shell, fresh.id, again)
        self.assertEqual([message.id for _activity, message in added], [fresh.id], 'добавление — первым уровнем')
        self.assertEqual([(change.kind, change.message_id) for _activity, change in seen], [(FEED_EDITED, fresh.id)],
                         'замена — правкой, не «добавлением» (которое получатель отбросил бы по id)')

    def test_a_batch_replacement_is_removals_then_inserts_chained_by_anchors(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        messages = [text(f'сообщение {index}') for index in range(5)]
        with as_module('tester'):
            for message in messages:
                kernel.activities.kernel_add_message_atomic(shell, message)
        seen = self._captured(kernel)
        new = [text('сжато 1'), text('сжато 2')]
        with as_module('tester'):
            kernel.activities.kernel_replace_feed_range_atomic(shell, messages[1].id, messages[3].id, tuple(new))
        self.assertEqual([(change.kind, change.message_id, change.anchor_id) for _activity, change in seen],
                         [(FEED_REMOVED, messages[1].id, None), (FEED_REMOVED, messages[2].id, None),
                          (FEED_REMOVED, messages[3].id, None),
                          (FEED_INSERTED, new[0].id, messages[0].id), (FEED_INSERTED, new[1].id, new[0].id)])

    def test_a_replacement_with_kept_messages_anchors_each_insert(self):
        """Я1 ТЗ `module_compress`: новые встают между сохранёнными — якорь у каждой вставки; повтор изменений на
        копии ленты даёт тот же порядок, что у оригинала."""
        kernel = self._parent()
        shell = self._shell(kernel)
        messages = [text(f'сообщение {index}') for index in range(5)]
        with as_module('tester'):
            for message in messages:
                kernel.activities.kernel_add_message_atomic(shell, message)
        mirror = self._ids(kernel, shell)
        seen = self._captured(kernel)
        new = [text('сжато 1'), text('сжато 2')]
        with as_module('tester'):
            kernel.activities.kernel_replace_feed_range_atomic(shell, messages[0].id, messages[3].id,
                                                               (new[0], (messages[2].id, (TextChunk('сжато'),)), new[1]))
        self.assertEqual([(change.kind, change.message_id, change.anchor_id) for _activity, change in seen],
                         [(FEED_REMOVED, messages[0].id, None), (FEED_REMOVED, messages[1].id, None),
                          (FEED_REMOVED, messages[3].id, None), (FEED_EDITED, messages[2].id, None),
                          (FEED_INSERTED, new[0].id, None), (FEED_INSERTED, new[1].id, messages[2].id)])
        for _activity, change in seen:
            if change.kind == FEED_REMOVED:
                mirror.remove(change.message_id)
            elif change.kind == FEED_EDITED:
                self.assertEqual(change.message.chunks_non_atomic()[0].text, 'сжато', 'правка — конечный вид')
            else:
                mirror.insert(0 if change.anchor_id is None else mirror.index(change.anchor_id) + 1, change.message_id)
        self.assertEqual(mirror, self._ids(kernel, shell))


class ChunkMetaInTheMirrorTest(_FeedMixin, ChannelsContractCase):
    """Вердикт (а) к мете чанка: менеджер лент знает, где лежит каждый чанк (укладка, вынимание, правка сообщения);
    правка меты чанка — правка каждого сообщения лент, где он лежит, и только их."""

    def test_chunk_meta_edit_is_an_edit_of_every_message_holding_it(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        shared = TextChunk('общий')
        one, two = Message((shared,)), Message((shared, TextChunk('второй')))
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(shell, one)
            kernel.activities.kernel_add_message_atomic(shell, two)
        seen = self._captured(kernel)
        held = kernel.activities.kernel_get_message_atomic(shell, one.id).chunks_non_atomic()[0]
        with as_module('tester'):
            held.meta.set(AREA_GLOBAL, 'mark', 1992)
        self.assertEqual(sorted((change.kind, change.message_id.value) for _activity, change in seen),
                         sorted([(FEED_EDITED, one.id.value), (FEED_EDITED, two.id.value)]))

    def test_a_chunk_taken_out_of_the_feed_no_longer_edits_it(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        message = text('один')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(shell, message)
        chunk = kernel.activities.kernel_get_message_atomic(shell, message.id).chunks_non_atomic()[0]
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(shell, message.id, TextChunk(' хвост'))
            kernel.activities.kernel_remove_chunk_atomic(shell, message.id, 0)
        seen = self._captured(kernel)
        with as_module('tester'):
            chunk.meta.set(AREA_GLOBAL, 'mark', 905)
        self.assertEqual(seen, [], 'чанк вынут из сообщения — правка его меты ленту не меняет')
        tail = kernel.activities.kernel_get_message_atomic(shell, message.id).chunks_non_atomic()[0]
        with as_module('tester'):
            kernel.activities.kernel_remove_message_atomic(shell, message.id)
        seen.clear()
        with as_module('tester'):
            tail.meta.set(AREA_GLOBAL, 'mark', 509)
        self.assertEqual(seen, [], 'сообщение удалено — его чанки больше ни в какой ленте')


class StreamingCollapseTest(_FeedMixin, ChannelsContractCase):
    def test_edits_of_one_message_collapse_into_the_last_queued_edit_only(self):
        """Вердикт по стримингу: правку поглощает последняя лежащая правка того же сообщения — писатель уложит конечный
        вид при отправке; между ними что-то другое — правка ставится заново (порядок не меняется)."""
        kernel = self._parent()
        shell = self._shell(kernel)
        reply, other = text('ответ'), text('другое')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(shell, reply)
            for piece in range(19):
                kernel.activities.kernel_append_chunk_atomic(shell, reply.id, TextChunk(f' {piece}'))
            kernel.activities.kernel_add_message_atomic(shell, other)
            kernel.activities.kernel_append_chunk_atomic(shell, reply.id, TextChunk(' 92'))
        queued = kernel.rooms.remote_room_of(shell).outbox_snapshot()
        self.assertEqual([(type(item).__name__, item.id) for item in queued],
                         [('Message', reply.id), ('FeedChange', reply.id), ('Message', other.id),
                          ('FeedChange', reply.id)])


class ApplyFeedChangeTest(_FeedMixin, ChannelsContractCase):
    def _feed(self, kernel, shell, *labels):
        messages = [text(label) for label in labels]
        with as_module('tester'):
            for message in messages:
                kernel.activities.kernel_add_message_atomic(shell, message)
        return messages

    def _apply(self, kernel, shell, change):
        with as_module('tester'):
            return kernel.activities.kernel_apply_feed_change_atomic(shell, change)

    def test_edit_replaces_the_final_form_keeping_id_and_author(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        one, = self._feed(kernel, shell, 'один')
        author = one.author
        final = Message((TextChunk('один, правка у собеседника'),), identifier=one.id)
        self.assertTrue(self._apply(kernel, shell, FeedChange(FEED_EDITED, one.id, final)))
        live = kernel.activities.kernel_get_message_atomic(shell, one.id)
        self.assertEqual(live.chunks_non_atomic()[0].text, 'один, правка у собеседника')
        self.assertEqual(live.author, author)
        self.assert_no_warnings(kernel)

    def test_edit_of_a_missing_message_is_an_orphan_warning_not_a_failure(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        ghost = text('нет у получателя')
        self.assertFalse(self._apply(kernel, shell, FeedChange(FEED_EDITED, ghost.id, ghost)))
        warnings = self.notifications(kernel, 'activities.feed_change_orphan', 'WARNING')
        self.assertTrue(warnings and ghost.id.value in warnings[0].payload)

    def test_removal_is_idempotent(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        one, two = self._feed(kernel, shell, 'один', 'два')
        self.assertTrue(self._apply(kernel, shell, FeedChange(FEED_REMOVED, one.id)))
        self.assertFalse(self._apply(kernel, shell, FeedChange(FEED_REMOVED, one.id)), 'второй раз — тишина')
        self.assertEqual(self._ids(kernel, shell), [two.id])
        self.assert_no_warnings(kernel)

    def test_insert_lands_after_its_anchor_at_the_start_or_at_the_end_with_a_warning(self):
        kernel = self._parent()
        shell = self._shell(kernel)
        one, two = self._feed(kernel, shell, 'один', 'два')
        between, start, lost = text('между'), text('в начало'), text('якорь потерян')
        self.assertTrue(self._apply(kernel, shell, FeedChange(FEED_INSERTED, between.id, between, one.id)))
        self.assertTrue(self._apply(kernel, shell, FeedChange(FEED_INSERTED, start.id, start, None)))
        self.assert_no_warnings(kernel)
        unknown = text('якорь, которого нет').id
        self.assertTrue(self._apply(kernel, shell, FeedChange(FEED_INSERTED, lost.id, lost, unknown)))
        self.assertEqual(self._ids(kernel, shell), [start.id, one.id, between.id, two.id, lost.id])
        self.assertTrue(self.notifications(kernel, 'activities.feed_change_orphan', 'WARNING'))
        self.assertFalse(self._apply(kernel, shell, FeedChange(FEED_INSERTED, between.id, between, two.id)),
                         'уже лежащее не вставляется второй раз (сверка по id, как у добавлений)')

    def test_only_the_main_room_feed_or_a_remote_room_shell_accepts_changes(self):
        kernel = self._parent()
        with as_module('tester'):
            create = kernel.activities.kernel_create_tool_room_atomic
            main = create(None, ToolLaunchParams('child_root', ()), 'local')      # первая комната без эмиттера — главная
            stray = create(None, ToolLaunchParams('child_root', ()), 'local')
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), main)
        root = kernel.activities.kernel_get_activity_atomic(main).root_id
        self.assertFalse(self._apply(kernel, root, FeedChange(FEED_REMOVED, text('x').id)), 'корневая главной — можно')
        with self.assertRaises(ActivityParamsError):
            self._apply(kernel, stray, FeedChange(FEED_REMOVED, text('x').id))


class FeedChangesOverTheChannelTest(_LoopPumpMixin, ChannelsAsyncContractCase):
    """Проекция оболочки над настоящим каналом мира: вниз — сообщение, затем его правка и удаление вторым уровнем в
    том же порядке; вверх — правка собеседника ложится в зеркало дверью применения, обратно не возвращается."""

    async def _started(self, kernel, room_id):
        room, peer = self._attach(kernel, room_id)
        await peer.next_unit_async(lambda unit: not Peer.is_message(unit))   # доклад о поддереве при присоединении
        room.start_sender()
        return room, peer

    @staticmethod
    def _is_change(unit):
        return unit.kind == KIND_OBJECT and isinstance(unit.value, FeedChange)

    async def test_down_the_message_then_its_edit_and_removal_in_order(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        room, peer = await self._started(kernel, room_id)
        one, two = text('один'), text('два')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, one)
            kernel.activities.kernel_add_message_atomic(room_id, two)
            kernel.activities.kernel_replace_or_add_message_atomic(room_id, one.id, text('один, правка'))
            kernel.activities.kernel_remove_message_atomic(room_id, two.id)
        got = []
        while len(got) < 4:
            unit = await peer.next_unit_async(lambda unit: Peer.is_message(unit) or self._is_change(unit))
            self.assertIsNotNone(unit, f'дошло {len(got)} из 4')
            got.append(unit.value)
        self.assertEqual([type(value) for value in got], [Message, Message, FeedChange, FeedChange])
        self.assertEqual((got[2].kind, got[2].message_id, got[2].message.chunks_non_atomic()[0].text),
                         (FEED_EDITED, one.id, 'один, правка'))
        self.assertEqual((got[3].kind, got[3].message_id), (FEED_REMOVED, two.id))
        self.assert_no_warnings(kernel)

    async def test_up_an_edit_of_the_peer_lands_in_the_mirror_and_is_not_echoed(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        room, peer = await self._started(kernel, room_id)
        reader = asyncio.ensure_future(room.projection.reader_async())
        self.addCleanup(reader.cancel)
        mine = text('у ребёнка')
        peer.send_message(mine)
        self.assertTrue(await wait_until_async(
            lambda: [m.id for m in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)] == [mine.id]))
        final = Message((TextChunk('у ребёнка, правка'),), identifier=mine.id)
        peer.send_object(FeedChange(FEED_EDITED, mine.id, final))
        self.assertTrue(await wait_until_async(
            lambda: kernel.activities.kernel_get_message_atomic(room_id, mine.id).chunks_non_atomic()[0].text
            == 'у ребёнка, правка'))
        echoed = [unit for unit in await peer.units_async() if Peer.is_message(unit) or self._is_change(unit)]
        self.assertEqual(echoed, [], 'положенное входом проекции обратно не уходит — ни добавление, ни правка')
        self.assert_no_warnings(kernel)

    async def test_crossed_edits_each_side_keeps_what_arrived_last(self):
        """ТЗ 1.15и §1.3, встречная правка (вердикт (а) к §4 п.1): родитель правит A, собеседник — тоже, не дождавшись
        правки родителя (ворота: правка собеседника уходит после того, как правка родителя легла в канал). У родителя
        остаётся пришедшая последней — правка собеседника; собеседнику доехала правка родителя — у него последней
        будет она. Эха нет: принятая правка не уходит обратно и не запускает встречную."""
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        room, peer = await self._started(kernel, room_id)
        reader = asyncio.ensure_future(room.projection.reader_async())
        self.addCleanup(reader.cancel)
        shared = text('общее')
        peer.send_message(shared)
        self.assertTrue(await wait_until_async(
            lambda: [m.id for m in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)] == [shared.id]))
        with as_module('tester'):
            kernel.activities.kernel_replace_or_add_message_atomic(room_id, shared.id, text('правит родитель'))
        down = await peer.next_unit_async(self._is_change)
        self.assertIsNotNone(down, 'правка родителя ушла вниз')
        self.assertEqual(down.value.message.chunks_non_atomic()[0].text, 'правит родитель')
        peer.send_object(FeedChange(FEED_EDITED, shared.id,
                                    Message((TextChunk('правит собеседник'),), identifier=shared.id)))
        self.assertTrue(await wait_until_async(
            lambda: kernel.activities.kernel_get_message_atomic(room_id, shared.id).chunks_non_atomic()[0].text
            == 'правит собеседник'), 'у родителя — пришедшая последней')
        echoed = [unit for unit in await peer.units_async() if Peer.is_message(unit) or self._is_change(unit)]
        self.assertEqual(echoed, [], 'принятая правка обратно не уходит')
        self.assertEqual(len(kernel.activities.kernel_get_feed_messages_non_atomic(room_id)), 1)
        self.assert_no_warnings(kernel)
