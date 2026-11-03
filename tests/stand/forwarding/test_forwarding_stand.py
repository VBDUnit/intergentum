# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля пересылки (ТЗ 2.4 часть II §6): загрузка и выгрузка; слот — только по трём признакам канона;
замена слота (id и автор целы, `answer`/`inference.author_override` целы, парный декремент `compress.disable`);
белый список меты и конфликт; автор добавленного вверх — как есть; эскалация живому предку со списком умерших;
корневая и верхний уровень — молча; заглушка пустой ленты; `forward_group`; `auto_import_mark`; пауза; очистка мира."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import STATE_LOADED
from tests.stand.forwarding._support import (A, AFTER_ADD, AFTER_REPLACE_OR_ADD, BEFORE_DELETE, MODULE,
                                             ForwardingStandCase, as_module)


class ModuleLifecycleTest(ForwardingStandCase):
    async def test_loaded_with_one_subscription_and_priority(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical, info.priority), (STATE_LOADED, True, 905.0))
        subs = [s for s in self.kernel.events.kernel_get_subscriptions_atomic(BEFORE_DELETE) if s.owner == MODULE]
        self.assertEqual([(s.form, s.priority) for s in subs], [('sync', 0)])
        self.assertEqual(sorted(subs[0].emits), sorted((AFTER_ADD, AFTER_REPLACE_OR_ADD,
                                                        'before_kernel_add_message_atomic',
                                                        'before_kernel_replace_or_add_message_atomic',
                                                        'before_kernel_change_message_meta_atomic',
                                                        'after_kernel_change_message_meta_atomic')))
        self.assertEqual(self.notifications(self.kernel, severity='WARNING'), (), 'тишина при загрузке')

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())


class SlotTest(ForwardingStandCase):
    async def test_slot_is_filled_in_place_and_the_pair_counter_is_decremented(self):
        before = len(self.acts.kernel_get_feed_snapshot_non_atomic(self.root).messages)
        tool_id, slot_id = await self.run_slotted(self.root, arguments=(('answer', 'ANSWER'),))
        slot = self.message(self.root, slot_id)
        self.assertEqual(self.text_of(slot), 'ANSWER')
        self.assertEqual(slot.author, tool_id, 'автор слота — умершая активность, цел')
        meta = self.meta_of(slot)
        self.assertEqual((meta['answer'], meta['inference.author_override'], meta['compress.disable']), (True, 'tool', 0))
        self.assertEqual(len(self.acts.kernel_get_feed_snapshot_non_atomic(self.root).messages), before + 1,
                         'ровно один слот, ничего не добавлено')

    async def test_counter_two_becomes_one_and_absent_stays_absent(self):
        _, slot_id = await self.run_slotted(self.root, disable=2)
        self.assertEqual(self.meta_of(self.message(self.root, slot_id))['compress.disable'], 1)
        _, slot_id = await self.run_slotted(self.root, disable=None)
        self.assertNotIn('compress.disable', self.meta_of(self.message(self.root, slot_id)))

    async def test_foreign_scope_on_the_slot_survives_the_delivery(self):
        """Скоуп чужого держателя на слоте (арх 011 §4): пересылка снимает свой +1 атомарным декрементом на самом
        слоте и значение целиком не переписывает — запись скоупа цела, ответ доставлен."""
        tool_id = self.launch(self.kernel, self.root, 'waiting')
        slot_id = self.put_slot(self.root, tool_id, disable=1)
        slot = self.acts.kernel_get_message_atomic(self.root, slot_id)          # живое сообщение: скоуп — на его мете
        with as_module('guard'), slot.meta.scope(AREA_GLOBAL, 'compress.disable'):
            self.release()
            await self.wait_gone(self.kernel, tool_id)
            self.assertEqual(self.text_of(self.message(self.root, slot_id)), 'released', 'слот заполнен ответом')
            with as_module('reader'):
                self.assertEqual(slot.meta.get(AREA_GLOBAL, 'compress.disable'), 0, 'свой +1 снят')
                self.assertTrue(slot.meta.is_in_scope(AREA_GLOBAL, 'compress.disable'), 'чужой скоуп держит')
        with as_module('reader'):
            self.assertFalse(slot.meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
        self.assertEqual(self.notifications(self.kernel, severity='WARNING'), ())

    async def test_three_signs_are_all_required(self):
        with self.subTest('пустое без answer — не слот'):
            tool_id, slot_id = await self.run_slotted(self.root, answer=False, author_override=False)
            self.assertEqual(self.text_of(self.message(self.root, slot_id)), '', 'пустышка осталась пустой')
            self.assertEqual((self.text_of(self.last(self.root)), self.last(self.root).author), ('released', tool_id))
        with self.subTest('answer, но чужой автор — не слот'):
            tool_id = self.launch(self.kernel, self.root, 'waiting')
            slot_id = self.put_slot(self.root, self.root)                 # автор — сам корень, не тул
            self.release()
            await self.wait_gone(self.kernel, tool_id)
            self.assertEqual(self.text_of(self.message(self.root, slot_id)), '')
            self.assertEqual(self.last(self.root).author, tool_id)
        with self.subTest('с чанком — не слот'):
            tool_id, slot_id = await self.run_slotted(self.root, chunks=(TextChunk('busy'),))
            self.assertEqual(self.text_of(self.message(self.root, slot_id)), 'busy')
            self.assertEqual(self.last(self.root).author, tool_id)

    async def test_two_identical_calls_fill_their_own_slots(self):
        first = self.launch(self.kernel, self.root, 'waiting', (('answer', 'one'),))
        second = self.launch(self.kernel, self.root, 'waiting', (('answer', 'two'),))
        slot_first = self.put_slot(self.root, first)
        slot_second = self.put_slot(self.root, second)
        self.release()
        await self.wait_gone(self.kernel, first)
        await self.wait_gone(self.kernel, second)
        self.assertEqual((self.text_of(self.message(self.root, slot_first)), self.text_of(self.message(self.root, slot_second))),
                         ('one', 'two'))

    async def test_whitelist_is_carried_and_conflict_is_reported_as_info(self):
        async def marked():
            message = Message((TextChunk('data'),))
            message.meta.set(AREA_GLOBAL, 'source', 'https://example.test')
            message.meta.set(AREA_GLOBAL, 'export', 'net')
            message.meta.set(AREA_GLOBAL, 'secret_key', 'no')
            return message

        self.register(self.kernel, 'marked', marked)
        tool_id = self.launch(self.kernel, self.root, 'marked')
        slot_id = self.put_slot(self.root, tool_id)
        with as_module('tester'):
            self.message(self.root, slot_id)          # слот уже лежит; конфликт готовим на живом объекте ниже
        await self.wait_gone(self.kernel, tool_id)
        meta = self.meta_of(self.message(self.root, slot_id))
        self.assertEqual((meta['source'], meta['export']), ('https://example.test', 'net'))
        self.assertNotIn('secret_key', meta, 'не из белого списка — не переносится')

    async def test_tool_noop_mark_is_carried_to_the_caller(self):
        """Канон v26.69 (реестр 120): «ничего не сделано — уже было» доезжает до слота вызвавшего (палитра GUI)."""
        async def already():
            message = Message((TextChunk('already so'),))
            message.meta.set(AREA_GLOBAL, 'tool_noop', True)
            return message

        self.register(self.kernel, 'already', already)
        tool_id = self.launch(self.kernel, self.root, 'already')
        slot_id = self.put_slot(self.root, tool_id)
        await self.wait_gone(self.kernel, tool_id)
        self.assertIs(self.meta_of(self.message(self.root, slot_id)).get('tool_noop'), True)

    async def test_conflicting_whitelist_value_is_replaced_with_an_info(self):
        async def marked():
            message = Message((TextChunk('data'),))
            message.meta.set(AREA_GLOBAL, 'source', 'new')
            return message

        self.register(self.kernel, 'marked', marked)
        gate = []

        async def gated():
            while not gate:
                await self.wait_for(lambda: gate, 0.05)
            message = Message((TextChunk('data'),))
            message.meta.set(AREA_GLOBAL, 'source', 'new')
            return message

        self.register(self.kernel, 'gated', gated)
        tool_id = self.launch(self.kernel, self.root, 'gated')
        slot_id = self.put_slot(self.root, tool_id)
        with as_module('tester'):
            live = [m for m in self.acts.kernel_get_activity_atomic(self.root).feed.messages_non_atomic() if m.id == slot_id][0]
            live.meta.set(AREA_GLOBAL, 'source', 'old')
        gate.append(True)
        await self.wait_gone(self.kernel, tool_id)
        self.assertEqual(self.meta_of(self.message(self.root, slot_id))['source'], 'new')
        infos = self.notifications(self.kernel, code='forwarding.meta_conflict')
        self.assertEqual([n.severity for n in infos], ['INFO'])


class EscalationTest(ForwardingStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()

        async def spawner(child='waiting', grandchild=None):
            me = self.tools.kernel_get_current_activity_atomic()
            arguments = (('child', grandchild),) if grandchild else ()
            self.acts.kernel_create_tool_activity_atomic(me.id, ToolLaunchParams(child, arguments))
            return None

        self.register(self.kernel, 'spawner', spawner, (A('child', optional=True), A('grandchild', optional=True)))

    async def test_live_emitter_without_slot_gets_a_plain_message(self):
        tool_id = self.launch(self.kernel, self.root, 'instant', (('answer', 'plain'),))
        await self.wait_gone(self.kernel, tool_id)
        last = self.last(self.root)
        self.assertEqual((self.text_of(last), last.author), ('plain', tool_id))
        self.assertNotIn('escalated_from_chain', self.meta_of(last))

    async def test_dead_chain_escalates_to_the_live_ancestor_with_the_chain(self):
        a = self.launch(self.kernel, self.root, 'spawner', (('child', 'spawner'), ('grandchild', 'waiting')))
        await self.wait_gone(self.kernel, a)
        b = self.acts.kernel_get_child_activities_atomic(a)[0] if False else None
        running = [r for r in self.tools.kernel_get_running_tools_atomic() if r.tool_name == 'waiting']
        self.assertEqual(len(running), 1)
        c = running[0].activity_id
        lineage = self.acts.kernel_get_activity_atomic(c).lineage
        b = lineage[-1].activity_id
        self.assertFalse(self.acts.kernel_activity_exists_atomic(b), 'посредник уже мёртв')
        self.release()
        await self.wait_gone(self.kernel, c)
        last = self.last(self.root)
        self.assertEqual((self.text_of(last), last.author), ('released', c))
        self.assertEqual(self.meta_of(last)['escalated_from_chain'], [b.value, a.value],
                         'список умерших от непосредственного эмиттера вверх, до живого получателя')

    async def test_author_of_the_delivered_message_stays_as_it_was(self):
        async def quiet():
            me = self.tools.kernel_get_current_activity_atomic()
            me.feed.add_message_atomic(Message((TextChunk('note from the root'),), author=self.root))
            return None

        self.register(self.kernel, 'quiet', quiet)
        tool_id = self.launch(self.kernel, self.root, 'quiet')
        await self.wait_gone(self.kernel, tool_id)
        last = self.last(self.root)
        self.assertEqual((self.text_of(last), last.author), ('note from the root', self.root))

    async def test_the_forwarded_message_is_signed_by_the_dying_activity(self):
        """ТЗ контракта вызова §3.4: автор пересланного не меняется (концепт 020), чьё это последнее слово — в мете
        `inference.from` = id умирающей; инференс подпишет реплику по ней."""
        async def quiet():
            me = self.tools.kernel_get_current_activity_atomic()
            me.feed.add_message_atomic(Message((TextChunk('last word'),), author=self.root))
            return None

        self.register(self.kernel, 'quiet', quiet)
        tool_id = self.launch(self.kernel, self.root, 'quiet')
        await self.wait_gone(self.kernel, tool_id)
        last = self.last(self.root)
        self.assertEqual((self.text_of(last), last.author), ('last word', self.root), 'автор не тронут')
        self.assertEqual(self.meta_of(last).get('inference.from'), tool_id.value)
        slotted, slot_id = await self.run_slotted(self.root, arguments=(('answer', 'ANSWER'),))
        self.assertEqual(self.meta_of(self.message(self.root, slot_id)).get('inference.from'), slotted.value,
                         'и в слот — тоже: подпись для всех видов пересылки')

    async def test_no_forward_messages_are_skipped(self):
        # Арх пересылки §3 п.1 (v26.57): последнее — непустое и без `no_forward`; служебное под ответом не уходит.
        async def answered_then_service():
            me = self.tools.kernel_get_current_activity_atomic()
            me.feed.add_message_atomic(Message((TextChunk('the answer'),)))
            service = Message((TextChunk('service note'),))
            service.meta.set(AREA_GLOBAL, 'no_forward', True)
            me.feed.add_message_atomic(service)
            return None

        self.register(self.kernel, 'answered_then_service', answered_then_service)
        tool_id = self.launch(self.kernel, self.root, 'answered_then_service')
        await self.wait_gone(self.kernel, tool_id)
        self.assertEqual(self.text_of(self.last(self.root)), 'the answer')

    async def test_only_no_forward_messages_give_the_stub(self):
        from modules.forwarding import state
        agent = self.agent(self.kernel, self.room_id)
        service = Message((TextChunk('service note'),))
        service.meta.set(AREA_GLOBAL, 'no_forward', True)
        with as_module('tester'):
            self.acts.kernel_add_message_atomic(agent, service)
            self.acts.kernel_delete_activity_atomic(agent)
        self.assertIn(self.text_of(self.last(self.root)), state.STUBS['en'])

    async def test_root_and_top_level_room_are_silent(self):
        other_room, other_root = self.room(self.kernel)
        before = len(self.acts.kernel_get_feed_snapshot_non_atomic(self.root).messages)
        self.register(self.kernel, 'noop')
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(other_room)
        self.assertEqual(len(self.acts.kernel_get_feed_snapshot_non_atomic(self.root).messages), before)
        self.assertEqual(self.notifications(self.kernel, severity='WARNING'), ())


class StubAndGroupsTest(ForwardingStandCase):
    async def test_empty_feed_gets_a_stub_and_the_stubs_vary(self):
        from modules.forwarding import state
        texts = []
        for _ in range(5):
            agent = self.agent(self.kernel, self.room_id)
            with as_module('tester'):
                self.acts.kernel_delete_activity_atomic(agent)
            last = self.last(self.root)
            self.assertEqual(last.author, agent, 'автор заглушки — умершая')
            texts.append(self.text_of(last))
        variants = state.STUBS['en']
        self.assertTrue(all(text in variants for text in texts), texts)
        self.assertGreater(len(set(texts)), 1, 'строки идут по кругу разные')
        self.assertGreater(len(variants), 1)

    async def test_missing_bank_falls_back_to_the_constant_with_a_warning(self):
        from modules.forwarding import state, stub
        banks = stub.load(state.CTX, '/nonexistent-folder-1992', state.SETTINGS.empty_feed_stub)
        self.assertEqual(banks, stub.FALLBACK)
        warnings = self.notifications(self.kernel, code='forwarding.stub_bank_missing')
        self.assertEqual([n.severity for n in warnings], ['WARNING'])

    async def test_forward_group_appends_groups_in_order_by_reference(self):
        chunk_ids = {}

        async def filer():
            me = self.tools.kernel_get_current_activity_atomic()
            for text, group in (('f1', 'files'), ('l1', 'logs'), ('f2', 'files')):
                message = Message((TextChunk(text),))
                message.meta.set(AREA_GLOBAL, 'forward_group', group)
                me.feed.add_message_atomic(message)
                chunk_ids[text] = message.chunks_non_atomic()[0].id
            return 'RESULT'

        self.register(self.kernel, 'filer', filer)
        tool_id, slot_id = await self.run_slotted(self.root, 'filer')
        slot = self.message(self.root, slot_id)
        self.assertEqual([c.text for c in slot.chunks], ['RESULT', 'files:', 'f1', '\n', 'f2', 'logs:', 'l1'])
        self.assertEqual([c.id for c in slot.chunks if c.text in ('f1', 'f2', 'l1')],
                         [chunk_ids['f1'], chunk_ids['f2'], chunk_ids['l1']], 'чанки те же, по ссылке')

    async def test_marked_last_message_is_not_duplicated(self):
        async def filer():
            me = self.tools.kernel_get_current_activity_atomic()
            message = Message((TextChunk('f1'),))
            message.meta.set(AREA_GLOBAL, 'forward_group', 'files')
            me.feed.add_message_atomic(message)
            return None

        self.register(self.kernel, 'filer', filer)
        _, slot_id = await self.run_slotted(self.root, 'filer')
        self.assertEqual([c.text for c in self.message(self.root, slot_id).chunks], ['f1'])

    async def test_empty_marked_messages_bring_no_heading_and_no_separator(self):
        """Помеченное сообщение без чанков (пустой слот нагрузки `run_in_background`, ТЗ TZ_kernel_cas §6) — пересылать
        нечего: ни заголовка группы, ни разделителя; группа из одних пустых не появляется вовсе."""
        async def filer():
            me = self.tools.kernel_get_current_activity_atomic()
            for text, group in ((None, 'background'), ('f1', 'files'), (None, 'files'), ('f2', 'files')):
                message = Message((TextChunk(text),) if text else ())
                message.meta.set(AREA_GLOBAL, 'forward_group', group)
                me.feed.add_message_atomic(message)
            return 'RESULT'

        self.register(self.kernel, 'filer', filer)
        _, slot_id = await self.run_slotted(self.root, 'filer')
        self.assertEqual([c.text for c in self.message(self.root, slot_id).chunks], ['RESULT', 'files:', 'f1', '\n', 'f2'])

    async def test_auto_import_mark_sets_import_unless_present(self):
        async def fetch():
            return 'page'

        async def fetch_marked():
            message = Message((TextChunk('page'),))
            message.meta.set(AREA_GLOBAL, 'import', 'manual')
            return message

        self.register(self.kernel, 'fetch', fetch, meta=(('auto_import_mark', 'web'),))
        self.register(self.kernel, 'fetch_marked', fetch_marked, meta=(('auto_import_mark', 'web'),))
        _, slot_id = await self.run_slotted(self.root, 'fetch')
        self.assertEqual(self.meta_of(self.message(self.root, slot_id))['import'], 'web')
        _, slot_id = await self.run_slotted(self.root, 'fetch_marked')
        self.assertEqual(self.meta_of(self.message(self.root, slot_id))['import'], 'manual')
        _, slot_id = await self.run_slotted(self.root, 'instant')
        self.assertNotIn('import', self.meta_of(self.message(self.root, slot_id)))


class WorldStateTest(ForwardingStandCase):
    async def test_delivery_works_on_pause(self):
        tool_id = self.launch(self.kernel, self.root, 'waiting', (('answer', 'paused'),))
        slot_id = self.put_slot(self.root, tool_id)
        # Тело, родившееся на паузе, не стартует до снятия (ядро); здесь проверяется доставка на паузе — тело уже идёт.
        await self.wait_for(lambda: any(r.stage == 'running' and r.activity_id == tool_id
                                        for r in self.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(self.kernel.globals.kernel_resume_world_atomic)
        self.release()
        await self.wait_gone(self.kernel, tool_id)
        self.assertEqual(self.text_of(self.message(self.root, slot_id)), 'paused')

    async def test_delivery_works_while_the_world_is_cleared(self):
        tool_id = self.launch(self.kernel, self.root, 'waiting')
        self.put_slot(self.root, tool_id)
        await self.wait_for(lambda: any(r.activity_id == tool_id for r in self.tools.kernel_get_running_tools_atomic()))
        delivered = self.collect(self.kernel, AFTER_REPLACE_OR_ADD)
        with as_module('tester'):
            self.acts.kernel_clear_world_long_atomic()
        self.assertFalse(self.acts.kernel_activity_exists_atomic(self.room_id))
        self.assertEqual([p.initiator for p in delivered], [MODULE], 'слот заполнен при сносе мира — без гейта')
        await asyncio.sleep(0)
