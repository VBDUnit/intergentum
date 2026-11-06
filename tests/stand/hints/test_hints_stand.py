# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля подсказок (ТЗ `TZ_phase3_hints_budget.md` §9): проза туда-обратно; повод и вставка под скоупом
`inference.disable`; счёт «каждые N ответов»; служебное и заглушённый агент — не повод; тулы «себе» и мягкий кэп;
`_for` — только своя комната; «все внутри» в новую комнату; выгрузка без следов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

MODULE = 'hints'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-hints-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


def meta(message):
    return {key.name: value for key, value in message.meta} if isinstance(message.meta, tuple) else {}


class HintsStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.api = importlib.import_module(f'modules.{MODULE}.public.api')
        self.state = importlib.import_module(f'modules.{MODULE}.state')
        self.prose = importlib.import_module(f'modules.{MODULE}.prose')

    def say(self, author=None, text='hello', activity=None, no_forward=False):
        message = Message((TextChunk(text),), author=author)
        if no_forward:
            message.meta.set(AREA_GLOBAL, 'no_forward', True)
        with as_module('tester'):
            return self.acts.kernel_add_message_atomic(activity or self.agent_id, message)

    def feed(self, activity=None):
        return self.acts.kernel_get_feed_snapshot_non_atomic(activity or self.agent_id).messages

    def reminders(self, activity=None):
        return [m for m in self.feed(activity) if meta(m).get('hint') is True]

    def declare(self, every='2 messages', scope='me', times=None, text='{Keep|Always keep} timecodes'):
        with as_module(MODULE):
            return self.api.hints_add_declaration(self.agent_id, text, every, scope, times)


class ProseTest(HintsStandCase):
    async def test_render_and_parse_round_trip(self):
        p = self.prose
        for scope in p.SCOPES:
            for kind in p.EVERY_KINDS:
                for times in (None, 4):
                    d = p.Declaration(scope, kind, 7, times, 'say «hi» {a|b} {{global.x}}.')
                    self.assertEqual(p.parse(p.render(d)), d)
        self.assertIsNone(p.parse('I will remind you every two messages: «x».'))


class OccasionTest(HintsStandCase):
    async def test_every_n_answers_inserts_under_the_occasion(self):
        declaration = self.declare(every='2 messages')
        self.say(self.agent_id, 'answer 1')
        self.say(None, 'user 1')
        self.assertEqual(self.reminders(), [], 'одного ответа мало')
        self.say(self.agent_id, 'answer 2')
        user = self.say(None, 'user 2')
        reminders = self.reminders()
        self.assertEqual(len(reminders), 1)
        reminder = reminders[0]
        feed = self.feed()
        self.assertEqual(feed[-2].id, user, 'напоминание — сразу под поводом')
        self.assertEqual(feed[-1].id, reminder.id)
        self.assertIsNone(reminder.author)
        self.assertEqual(meta(reminder)['hint.of'], declaration.value)
        self.assertIs(meta(reminder)['no_forward'], True)
        self.assertIn(reminder.chunks[0].text, ('Keep timecodes', 'Always keep timecodes'))
        self.assertFalse(self.acts.kernel_get_activity_atomic(self.agent_id).meta.is_in_scope(
            AREA_GLOBAL, 'inference.disable'), 'скоуп снят после вставки')
        self.say(None, 'user 3')
        self.assertEqual(len(self.reminders()), 1, 'отсчёт — от прошлого напоминания')

    async def test_service_and_muted_agent_are_not_occasions(self):
        self.declare(every='1 messages')
        self.say(self.agent_id, 'answer')
        self.say(None, 'service', no_forward=True)
        self.assertEqual(self.reminders(), [])
        agent = self.acts.kernel_get_activity_atomic(self.agent_id)
        with as_module('roles'):
            with agent.meta.scope(AREA_GLOBAL, 'inference.disable'):
                self.say(None, 'while muted')
        self.assertEqual(self.reminders(), [])
        self.say(None, 'now')
        self.assertEqual(len(self.reminders()), 1)

    async def test_times_ends_the_declaration(self):
        self.declare(every='1 messages', times=1)
        for index in range(3):
            self.say(self.agent_id, f'answer {index}')
            self.say(None, f'user {index}')
        self.assertEqual(len(self.reminders()), 1)


class ToolsTest(HintsStandCase):
    async def answer(self, name, *arguments):
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.acts.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages
        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', grab, module='grab')
        launched.append(self.launch(self.kernel, self.agent_id, name, tuple(arguments)))
        await self.wait_gone(self.kernel, launched[0])
        return ''.join(c.text for c in feeds['feed'][-1].chunks if hasattr(c, 'text'))

    async def test_set_reminder_puts_a_declaration_by_the_agent(self):
        text = await self.answer('reminder', ('operation', 'set'), ('text', 'check twice'), ('every', '3 messages'))
        self.assertIn('I will remind you every 3 messages, 20 times: «check twice».', text)
        declarations = [m for m in self.feed() if meta(m).get('hint.declaration') is True]
        self.assertEqual(len(declarations), 1)
        self.assertEqual(meta(declarations[0])['hint.by'], self.agent_id.value)
        again = await self.answer('reminder', ('operation', 'set'), ('text', 'check twice'), ('every', '3 messages'))
        self.assertIn(declarations[0].id.value, again, 'дубль не ставится')

    async def test_minimum_period_and_bad_arguments_are_refused(self):
        self.assertIn('30', await self.answer('reminder', ('operation', 'set'), ('text', 'x'), ('every', '5 minutes')))
        self.assertIn('every', await self.answer('reminder', ('operation', 'set'), ('text', 'x'), ('every', 'often')))
        self.assertIn('times', await self.answer('reminder', ('operation', 'set'), ('text', 'x'), ('every', '3 messages'),
                                                 ('times', '-1')))

    async def test_hard_cap_refuses_with_the_list(self):
        self.state.SETTINGS.softcap.soft = 1        # одно — молча, со второго — жёсткий предел без броска
        self.state.SETTINGS.softcap.hard = 1
        await self.answer('reminder', ('operation', 'set'), ('text', 'first'), ('every', '3 messages'))
        text = await self.answer('reminder', ('operation', 'set'), ('text', 'second'), ('every', '3 messages'))
        self.assertIn('first', text)
        self.assertEqual(len([m for m in self.feed() if meta(m).get('hint.declaration') is True]), 1)

    async def test_remove_and_change_only_own_declarations(self):
        await self.answer('reminder', ('operation', 'set'), ('text', 'first'), ('every', '3 messages'))
        declaration = [m for m in self.feed() if meta(m).get('hint.declaration') is True][0]
        changed = await self.answer('reminder', ('operation', 'set'), ('declaration_id', declaration.id.value),
                                    ('every', '4 messages'))
        self.assertIn('every 4 messages', changed, 'set с id декларации — правка, не новая')
        self.assertEqual(len([m for m in self.feed() if meta(m).get('hint.declaration') is True]), 1)
        removed = await self.answer('reminder', ('operation', 'remove'), ('declaration_id', declaration.id.value))
        self.assertIn(declaration.id.value, removed)
        self.assertEqual([m for m in self.feed() if meta(m).get('hint.declaration') is True], [])

    async def test_one_tool_with_an_operation(self):
        """Решение владельца 04.11: три тула напоминаний себе — один `reminder` с `operation`; неизвестная операция и
        лишние для операции аргументы — отказ, который называет, что есть."""
        for name in ('set_reminder', 'remove_reminder', 'change_reminder'):
            self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        unknown = await self.answer('reminder', ('operation', 'add'), ('text', 'x'), ('every', '3 messages'))
        self.assertIn('set', unknown)
        self.assertIn('remove', unknown)
        extra = await self.answer('reminder', ('operation', 'remove'), ('declaration_id', 'msg_x'), ('text', 'x'))
        self.assertIn('text', extra)
        missing = await self.answer('reminder', ('operation', 'remove'))
        self.assertIn('declaration_id', missing)
        self.assertEqual([m for m in self.feed() if meta(m).get('hint.declaration') is True], [])

    async def test_for_tool_stays_inside_the_room(self):
        other_room, _other_root = self.room(self.kernel)
        stranger = self.agent(self.kernel, other_room)
        text = await self.answer('reminder_for', ('target_activity_id', stranger.value), ('operation', 'set'),
                                 ('text', 'x'), ('every', '3 messages'))
        self.assertIn('outside', text)
        neighbour = self.agent(self.kernel, self.room_id)
        await self.answer('reminder_for', ('target_activity_id', neighbour.value), ('operation', 'set'),
                          ('text', 'mind the format'), ('every', '3 messages'))
        listed = await self.answer('reminder_for', ('target_activity_id', neighbour.value), ('operation', 'list'))
        self.assertIn('mind the format', listed)
        self.assertIn(self.agent_id.value, listed, 'видно, кто поставил')

    async def test_one_for_tool_with_an_operation(self):
        """ТЗ «Порядок 04.11» §2б: четыре тула «другому агенту» — один `reminder_for` с `operation` set / remove /
        list; отказы — как у `reminder`; `scope` чужому — только me; прямое разрешение — как у прежних."""
        for name in ('set_reminder_for', 'remove_reminder_for', 'change_reminder_for', 'list_reminders_for'):
            self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        info = self.kernel.tools.kernel_get_tool_info_atomic('reminder_for')
        self.assertTrue(dict(info.meta).get('only_direct_resolution'), 'прямое разрешение — как у прежних')
        neighbour = self.agent(self.kernel, self.room_id)
        target = ('target_activity_id', neighbour.value)
        unknown = await self.answer('reminder_for', target, ('operation', 'add'))
        for word in ('set', 'remove', 'list'):
            self.assertIn(word, unknown)
        self.assertIn('me', await self.answer('reminder_for', target, ('operation', 'set'), ('text', 'x'),
                                              ('every', '3 messages'), ('scope', 'everything_inside')))
        self.assertIn('every', await self.answer('reminder_for', target, ('operation', 'set'), ('text', 'x')))
        self.assertIn('declaration_id', await self.answer('reminder_for', target, ('operation', 'remove')))
        self.assertIn('text', await self.answer('reminder_for', target, ('operation', 'list'), ('text', 'x')))
        await self.answer('reminder_for', target, ('operation', 'set'), ('text', 'first'), ('every', '3 messages'))
        declaration = [m for m in self.feed(neighbour) if meta(m).get('hint.declaration') is True][0]
        changed = await self.answer('reminder_for', target, ('operation', 'set'),
                                    ('declaration_id', declaration.id.value), ('every', '4 messages'))
        self.assertIn('every 4 messages', changed, 'set с id декларации — правка')
        self.assertEqual(len([m for m in self.feed(neighbour) if meta(m).get('hint.declaration') is True]), 1)
        removed = await self.answer('reminder_for', target, ('operation', 'remove'),
                                    ('declaration_id', declaration.id.value))
        self.assertIn(declaration.id.value, removed)
        self.assertEqual([m for m in self.feed(neighbour) if meta(m).get('hint.declaration') is True], [])


class RoomsAndUnloadTest(HintsStandCase):
    async def test_everything_inside_goes_into_a_new_room(self):
        self.declare(every='3 messages', scope='everything_inside', text='be brief')
        room_id, root = self.room(self.kernel, emitter=self.agent_id)
        copies = [m for m in self.feed(root) if meta(m).get('hint.declaration') is True]
        self.assertEqual(len(copies), 1)
        self.assertIn('everyone inside', copies[0].chunks[0].text)

    async def test_unload_leaves_nothing(self):
        module = importlib.import_module(f'modules.{MODULE}.main')
        ctx = self.state.CTX
        module.unload(ctx)
        for name in ('reminder', 'reminder_for'):
            self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic(name))
        self.assertEqual(self.notifications(self.kernel, severity='WARNING'), ())


class GuiTest(HintsStandCase):
    async def call(self, name, *args):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async('hints', name, *args)

    async def test_tab_adds_changes_and_removes_own_declarations(self):
        row = {'id': '', 'text': 'mind the format', 'every': '4 messages', 'scope': 'me', 'times': 0}
        self.assertEqual(await self.call('gui_activity_settings_set', self.agent_id, 'hints',
                                         {'declarations': [row]}, (), {}), {'declarations': None})
        rows = (await self.call('gui_activity_settings_get', self.agent_id, 'hints', {}))['declarations']['value']
        self.assertEqual(len(rows), 1)
        rows[0]['every'] = '6 messages'
        await self.call('gui_activity_settings_set', self.agent_id, 'hints', {'declarations': rows}, (), {})
        rows = (await self.call('gui_activity_settings_get', self.agent_id, 'hints', {}))['declarations']['value']
        self.assertEqual(rows[0]['every'], '6 messages')
        await self.call('gui_activity_settings_set', self.agent_id, 'hints', {'declarations': []}, (), {})
        rows = (await self.call('gui_activity_settings_get', self.agent_id, 'hints', {}))['declarations']['value']
        self.assertEqual(rows, [])


CLOCK_KEY = 'hint.clock'


def text_of(message):
    return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))


class CreationTest(HintsStandCase):
    """Печать при создании агента (решения владельца 06.11): системный промпт для всех, дата, время, пояс — у каждого
    «писать ли» и шаблон рендера ядра; текст готовит кеш модуля вне замка. Кладётся на первом поводе в начало ленты:
    агент без задачи сам по себе не заговорит, а печать стоит до задачи."""

    def clock_messages(self, activity=None):
        return [m for m in self.feed(activity) if meta(m).get(CLOCK_KEY) is True]

    def today(self):
        from kernel import system_acts
        return system_acts.local_datetime().strftime('%Y-%m-%d')

    async def test_a_bare_agent_gets_nothing_until_a_message_comes(self):
        self.assertEqual(self.feed(), ())

    async def test_the_first_message_brings_the_print_to_the_start_of_the_feed(self):
        self.say(None, 'task')
        feed = self.feed()
        self.assertEqual(len(feed), 2)
        message = feed[0]
        self.assertIs(meta(message).get(CLOCK_KEY), True, 'печать — первой, до задачи')
        text = text_of(message)
        self.assertIn(f'Now: {self.today()}', text)
        self.assertIn('Time: ', text)
        self.assertNotIn('Time zone', text, 'пояс по умолчанию выключен')
        self.assertIsNone(message.author)
        self.assertIs(meta(message)['no_forward'], True)
        self.assertNotIn('hint', meta(message), 'это не напоминание декларации')
        self.assertFalse(self.acts.kernel_get_activity_atomic(self.agent_id).meta.is_in_scope(
            AREA_GLOBAL, 'inference.disable'))
        self.say(self.agent_id, 'answer')
        self.say(None, 'next')
        self.assertEqual(len(self.clock_messages()), 1, 'печать — один раз')

    async def test_an_agent_that_already_answered_gets_no_print(self):
        self.say(self.agent_id, 'an answer from before the print existed')
        self.say(None, 'task')
        self.assertEqual(self.clock_messages(), [])

    async def test_settings_switch_the_parts(self):
        clock = importlib.import_module(f'modules.{MODULE}.clock')
        creation = self.state.SETTINGS.creation
        creation.system_prompt_enabled = True
        creation.system_prompt = 'Be {{global.kernel_language}} and brief.'
        creation.zone_enabled = True
        creation.time_enabled = False
        clock.refresh(self.state.CTX)
        self.say(None, 'task')
        [message] = self.clock_messages()
        text = text_of(message)
        self.assertTrue(text.startswith('Be '), text)
        self.assertNotIn('{{', text)
        self.assertIn('Time zone: UTC', text)
        self.assertNotIn('Time: ', text)

    async def test_nothing_enabled_prints_nothing(self):
        clock = importlib.import_module(f'modules.{MODULE}.clock')
        creation = self.state.SETTINGS.creation
        creation.date_enabled = creation.time_enabled = creation.zone_enabled = creation.system_prompt_enabled = False
        clock.refresh(self.state.CTX)
        self.say(None, 'task')
        self.assertEqual(self.clock_messages(), [])

    async def test_the_root_agent_of_a_new_room_gets_it_too(self):
        _room_id, root = self.room(self.kernel, emitter=self.agent_id)
        self.say(None, 'task', activity=root)
        self.assertEqual(len(self.clock_messages(root)), 1)


class StockTest(HintsStandCase):
    """Стоковые напоминания (решение владельца 06.11): из настроек модуля, на всех агентов с загрузки, как будто
    объявлены «всем внутри» в корне каждой комнаты; в поставке — дата и время раз в 60 минут без предела раз."""

    async def test_the_stock_time_reminder_is_shipped(self):
        stock = self.state.SETTINGS.stock
        self.assertIn('time', stock)
        self.assertEqual((stock['time'].every, stock['time'].times), ('60 minutes', 0))
        self.assertIn('{{now.date}}', stock['time'].text)

    async def test_a_stock_reminder_fires_by_its_period_with_the_live_date(self):
        clock = importlib.import_module(f'modules.{MODULE}.clock')
        self.state.SETTINGS.stock['time'].every = '1 messages'
        clock.refresh(self.state.CTX)
        self.say(self.agent_id, 'answer')
        self.say(None, 'user')
        reminders = self.reminders()
        self.assertEqual(len(reminders), 1)
        self.assertEqual(meta(reminders[0])['hint.of'], 'stock:time')
        self.assertIn(CreationTest.today(self), text_of(reminders[0]))
        self.say(self.agent_id, 'answer 2')
        self.say(None, 'user 2')
        self.assertEqual(len(self.reminders()), 2, 'без предела раз')

    async def test_minutes_count_from_the_birth_of_the_agent(self):
        self.say(self.agent_id, 'answer')
        self.say(None, 'user')
        self.assertEqual(self.reminders(), [], 'час с рождения агента ещё не прошёл')
