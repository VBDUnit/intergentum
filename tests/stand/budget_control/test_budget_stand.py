# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля контроля бюджетов (ТЗ `TZ_phase3_hints_budget.md` §9): настоящий инференс (подписка на его
публичные события, факт расхода — его шиной), учёт по финалу; эскалация по комнатам; `usd` только у облачных;
производные со своей памятью (сброс одной статьи не трогает другую); затенение и absent; сброс с барьером и насквозь;
напоминание под поводом по трём броскам; тул статуса; слепок CSV; выгрузка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

MODULES = ('inference', 'budget_control')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-budget-')
        atexit.register(shutil.rmtree, folder, True)
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


def meta(message):
    return {key.name: value for key, value in message.meta}


class BudgetStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        load_modules(self.kernel, module_set(), {'inference': {'critical': False}, 'budget_control': {'critical': True}})
        self.state = importlib.import_module('modules.budget_control.state')
        self.api = importlib.import_module('modules.budget_control.public.api')
        self.periods = importlib.import_module('modules.budget_control.periods')
        self.pressure = importlib.import_module('modules.budget_control.pressure')
        self.handlers = importlib.import_module('modules.budget_control.handlers.inference')
        self.room_id, self.root = self.room(self.kernel)
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.placements = {'cloudy': 'cloud', 'homebox': 'local'}
        self.handlers.placement_of = lambda ctx, provider: self.placements.get(provider)

    def publish(self, event, payload):
        events = importlib.import_module('modules.inference.public.events')
        ctx = importlib.import_module('modules.inference.state').CTX
        events.publish(ctx, event, payload)

    async def generation(self, provider='cloudy', agent=None, input_tokens=1000, cached=400, output=200,
                         reasoning=0, wall_ms=1500, interrupted=False, exact=True):
        agent = agent or self.agent_id
        self.publish('before_send', {'activity_id': agent, 'provider': provider, 'model': 'm',
                                     'tokens': {'tools': 100, 'system': 100, 'messages': 800}})
        row = (lambda v: {'value': v, 'accuracy': 'exact'}) if exact else (lambda v: {'value': None, 'accuracy': 'absent'})
        usage = {'input': row(input_tokens), 'cached_read': row(cached), 'output': {'value': output, 'accuracy': 'exact'},
                 'reasoning': {'value': reasoning, 'accuracy': 'exact'}, 'wall_ms': {'value': wall_ms, 'accuracy': 'exact'}}
        event = 'after_receive_interrupted' if interrupted else 'after_receive_completed'
        self.publish(event, {'activity_id': agent, 'provider': provider, 'model': 'm', 'message_id': None,
                             'usage': usage})
        before = self.spent(agent)['total'].get('generations', 0)
        await self.wait_for(lambda: self.spent(agent)['total'].get('generations', 0) > before, 5)

    def spent(self, target):
        with as_module('tester'):
            return self.api.budget_get_spent(target)

    def reset(self, room, article):
        """Ручной сброс — через ядро, как зовёт любой модуль (обязательная процедура 060)."""
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_non_atomic('budget_control', 'budget_reset', room,
                                                                              article)

    def set_budget(self, room, article, value, **options):
        room_activity = self.acts.kernel_get_activity_atomic(room)
        with as_module('tester'):
            room_activity.meta.set(AREA_GLOBAL, f'budget.{article}', value)
            for suffix, option in options.items():
                room_activity.meta.set(AREA_GLOBAL, f'budget.{article}.{suffix}', option)


class AccountingTest(BudgetStandCase):
    async def test_completed_generation_escalates_to_the_rooms(self):
        await self.generation()
        await self.wait_for(lambda: self.spent(self.agent_id)['providers'].get('cloudy'), 5)
        agent = self.spent(self.agent_id)['providers']['cloudy']
        self.assertEqual(agent['tokens_full'], 600, 'новые = input − cached_read')
        self.assertEqual(agent['tokens_hidden'], 400)
        self.assertEqual(agent['tokens_out'], 200)
        self.assertEqual(agent['tokens'], 800)
        self.assertEqual(agent['generations'], 1)
        self.assertEqual(self.spent(self.room_id)['providers']['cloudy']['tokens'], 800, 'эскалация в комнату')
        self.assertEqual(self.spent(self.room_id)['total']['time_wall'], 1500, 'голый складываемый вид')
        usd = agent['usd']
        self.assertAlmostEqual(usd, 600 * 4e-6 + 400 * 0.2e-6 + 200 * 20e-6, places=6)

    async def test_local_provider_gets_no_money_and_estimate_without_exact(self):
        await self.generation(provider='homebox', exact=False)
        await self.wait_for(lambda: self.spent(self.agent_id)['providers'].get('homebox'), 5)
        local = self.spent(self.agent_id)['providers']['homebox']
        self.assertNotIn('usd', local, 'локальным денег нет')
        self.assertEqual(local['tokens_full'], 1000, 'нет точного input — оценка сборки целиком в новые')

    async def test_interruption_is_counted(self):
        await self.generation(interrupted=True)
        await self.wait_for(lambda: self.spent(self.agent_id)['total'].get('interruptions'), 5)
        self.assertEqual(self.spent(self.agent_id)['total']['interruptions'], 1)


class ArticlesTest(BudgetStandCase):
    async def test_hopelessness_shadowing_and_absent(self):
        with as_module('tester'):
            self.assertEqual(self.api.budget_get_hopelessness(self.agent_id), {'articles': {}, 'max': None})
        await self.generation()
        await self.wait_for(lambda: self.spent(self.room_id)['providers'].get('cloudy'), 5)
        self.set_budget(self.room_id, 'cloudy.tokens', 1000)
        with as_module('tester'):
            found = self.api.budget_get_hopelessness(self.agent_id)
        self.assertAlmostEqual(found['articles']['cloudy.tokens'], 0.8)
        self.set_budget(self.room_id, 'tokens', 10)
        with as_module('tester'):
            self.assertNotIn('tokens', self.api.budget_get_hopelessness(self.agent_id)['articles'],
                             'голая статья на нескладываемой единице — мертва')

    async def test_reset_of_one_article_does_not_touch_another(self):
        await self.generation()
        await self.wait_for(lambda: self.spent(self.room_id)['providers'].get('cloudy'), 5)
        self.set_budget(self.room_id, 'cloudy.tokens', 1000)
        self.set_budget(self.room_id, 'usd', 1.0)
        with as_module('tester'):
            self.assertTrue(self.reset(self.room_id, 'cloudy.tokens'))
        room = self.spent(self.room_id)
        self.assertEqual(room['providers']['cloudy']['tokens'], 0)
        self.assertGreater(room['total']['usd'], 0, 'деньги — своя ячейка, сброс токенов их не трогает')
        self.assertIn('cloudy.tokens', room['reset_at'])

    async def test_reset_without_own_budget_is_denied(self):
        with as_module('tester'):
            self.assertFalse(self.reset(self.room_id, 'cloudy.tokens'))
        self.assertEqual(len(self.notifications(self.kernel, code='budget_control.reset_denied')), 1)

    async def test_barrier_and_through(self):
        inner_room, inner_root = self.room(self.kernel, emitter=self.agent_id)
        await self.generation(agent=inner_root)
        await self.wait_for(lambda: self.spent(inner_room)['providers'].get('cloudy'), 5)
        self.set_budget(self.room_id, 'cloudy.tokens', 10000)
        self.set_budget(inner_room, 'cloudy.tokens', 10000)
        self.reset(self.room_id, 'cloudy.tokens')
        self.assertEqual(self.spent(inner_room)['providers']['cloudy']['tokens'], 800, 'барьер суверенитета')
        self.set_budget(self.room_id, 'cloudy.tokens', 10000, reset_through=True)
        self.reset(self.room_id, 'cloudy.tokens')
        self.assertEqual(self.spent(inner_room)['providers']['cloudy']['tokens'], 0, 'насквозь')


class StatisticsTest(BudgetStandCase):
    async def call(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async('budget_control', function, *args)

    async def overall(self, gui_id, args=None):
        return await self.call('gui_custom_tab_call', 'statistics', 'get_summary', args,
                               {'gui': gui_id.value, 'language': 'en'})

    async def personal(self, agent_id):
        return await self.call('gui_activity_settings_get', agent_id, 'budget_pressure', {'language': 'en'})

    async def test_process_and_agent_usage_use_their_own_counters(self):
        inner_room, inner_agent = self.room(self.kernel, emitter=self.agent_id)
        root_gui = self.tool(self.kernel, self.agent_id)
        inner_gui = self.tool(self.kernel, inner_agent)
        self.assertEqual(await self.overall(root_gui), {'status': 'ok', 'enabled': True, 'rows': []})
        self.assertEqual(await self.overall(inner_gui), {'status': 'unavailable'})
        with self.assertRaisesRegex(ValueError, 'without arguments'):
            await self.overall(root_gui, {'activity': inner_agent.value})

        await self.generation()
        await self.generation(provider='homebox', agent=inner_agent, output=500, interrupted=True)
        outer_settings = await self.personal(self.agent_id)
        inner_settings = await self.personal(inner_agent)
        self.assertEqual(outer_settings['pressure']['value'], [])
        self.assertEqual(inner_settings['pressure']['value'], [])
        self.assertTrue(outer_settings['personal_usage']['readonly'])
        self.assertIn('cloudy · Output tokens: 200', outer_settings['personal_usage']['value'].splitlines())
        self.assertIn('homebox · Output tokens: 500', inner_settings['personal_usage']['value'].splitlines())

        overall = await self.overall(root_gui)
        values = {(row['provider'], row['metric']): row['value'] for row in overall['rows']}
        self.assertEqual(values[(None, 'generations')], 2)
        self.assertEqual(values[(None, 'interruptions')], 1)
        self.assertEqual(values[(None, 'time_wall')], 3)
        self.assertEqual(values[('cloudy', 'tokens_out')], 200)
        self.assertEqual(values[('homebox', 'tokens_out')], 500)
        self.assertNotIn((None, 'tokens_out'), values)
        self.assertNotIn(('homebox', 'usd'), values)
        self.assertNotIn(('cloudy', 'interruptions'), values)

        self.set_budget(self.room_id, 'homebox.tokens_out', 1000)
        pressure = (await self.personal(self.agent_id))['pressure']['value']
        self.assertEqual([(row['holder'], row['spent']) for row in pressure], [(self.room_id.value, 500)])
        self.assertTrue(self.reset(self.room_id, 'homebox.tokens_out'))
        after_reset = (await self.overall(root_gui))['rows']
        reset_row = next(row for row in after_reset if (row['provider'], row['metric']) == ('homebox', 'tokens_out'))
        self.assertEqual(reset_row['value'], 0)
        self.assertTrue(reset_row['reset_at'])
        self.assertEqual(next(row['value'] for row in after_reset if row['metric'] == 'generations'), 2)

        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(inner_room)
        self.state.SETTINGS.metrics.enabled = False
        self.assertEqual(await self.overall(root_gui), {'status': 'ok', 'enabled': False, 'rows': after_reset})
        personal = (await self.personal(self.agent_id))['personal_usage']['value'].splitlines()
        self.assertIn('Usage tracking is disabled', personal)
        self.assertIn('cloudy · Output tokens: 200', personal)


class PressureTest(BudgetStandCase):
    def say(self, author=None, text='hello'):
        with as_module('tester'):
            return self.acts.kernel_add_message_atomic(self.agent_id, Message((TextChunk(text),), author=author))

    def reminders(self):
        feed = self.acts.kernel_get_feed_snapshot_non_atomic(self.agent_id).messages
        return [m for m in feed if 'budget_control.reminder' in meta(m)]

    async def test_no_budget_no_reminders_and_exhausted_budget_reminds(self):
        self.state.SETTINGS.reminders.probability_curve = [[0.0, 1.0], [10.0, 1.0]]
        self.say(None, 'user')
        self.assertEqual(self.reminders(), [], 'нет бюджета — политика молчит')
        await self.generation()
        await self.wait_for(lambda: self.spent(self.room_id)['providers'].get('cloudy'), 5)
        self.set_budget(self.room_id, 'cloudy.tokens', 100)
        occasion = self.say(None, 'user again')
        reminders = self.reminders()
        self.assertEqual(len(reminders), 1)
        self.assertIs(meta(reminders[0])['no_forward'], True)
        feed = self.acts.kernel_get_feed_snapshot_non_atomic(self.agent_id).messages
        self.assertEqual(feed[-2].id, occasion)
        self.assertIsNone(reminders[0].author)

    async def test_curve_and_groups(self):
        pressure = self.pressure
        self.assertEqual(pressure.curve([[0, 0], [1, 0.5]], 0.5), 0.25)
        self.assertEqual(pressure.curve([[0, 0], [1, 0.5]], 3), 0.5)
        for group in ('weak', 'medium', 'strong'):
            self.assertTrue(self.state.BANKS[group], f'банк {group} готов')
        self.assertGreaterEqual(len(self.state.BANKS['strong']), 80)


class ToolAndUnloadTest(BudgetStandCase):
    async def test_status_tool_without_and_with_budgets(self):
        async def answer():
            feeds = {}
            launched = []

            def grab(payload):
                if launched and payload.activity_id == launched[0]:
                    feeds['feed'] = self.acts.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages
            self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', grab, module='grab')
            launched.append(self.launch(self.kernel, self.agent_id, 'get_budget_status', ()))
            await self.wait_gone(self.kernel, launched[0])
            return ''.join(c.text for c in feeds['feed'][-1].chunks if hasattr(c, 'text'))
        self.assertIn('spend freely', await answer())
        self.set_budget(self.room_id, 'cloudy.tokens', 1000)
        self.assertIn('cloudy.tokens', await answer())

    async def test_unload_leaves_nothing(self):
        module = importlib.import_module('modules.budget_control.main')
        module.unload(self.state.CTX)
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('get_budget_status'))
        events = importlib.import_module('modules.inference.public.events')
        hub = importlib.import_module('modules.inference.state').EVENTS
        for event in ('before_send', 'after_receive_completed', 'after_receive_interrupted'):
            self.assertEqual(hub._handlers[event].snapshot(), (), f'подписка на {event} снята')
        self.assertIsNotNone(events)


class PeriodsTest(BudgetStandCase):
    async def test_reset_condition_fires_only_on_false_to_true(self):
        await self.generation()
        await self.wait_for(lambda: self.spent(self.room_id)['providers'].get('cloudy'), 5)
        condition = 'assert: dict.value_asserts\nkey: hour\ninner:\n  assert: num.greater_or_equal\n  value: {}\n'
        self.set_budget(self.room_id, 'cloudy.tokens', 10000, reset=condition.format(0))
        ctx = self.state.CTX

        async def tick():                                # тик — задачей модуля, как его ведёт сам модуль
            handle = ctx.kernel_spawn_task_non_atomic(self.periods.tick_async, ctx, name='tick', awaited=True)
            await handle.result_async(lambda: ctx.is_alive)
        await tick()
        self.assertEqual(self.spent(self.room_id)['providers']['cloudy']['tokens'], 800,
                         'первая проверка только запоминает: истинное при старте не сбрасывает')
        self.set_budget(self.room_id, 'cloudy.tokens', 10000, reset=condition.format(99))
        await tick()
        self.set_budget(self.room_id, 'cloudy.tokens', 10000, reset=condition.format(0))
        self.state.SETTINGS.snapshots.on_reset = False
        await tick()
        self.assertEqual(self.spent(self.room_id)['providers']['cloudy']['tokens'], 0, 'переход ложь → истина')

    async def test_csv_snapshot_to_a_given_path(self):
        await self.generation()
        await self.wait_for(lambda: self.spent(self.room_id)['providers'].get('cloudy'), 5)
        path = os.path.join(self.tmp_dir('budget-csv-'), 'snap.csv')
        with as_module('tester'):
            written = await self.kernel.modules.kernel_call_module_function_async('budget_control', 'budget_snapshot',
                                                                                  None, path)
        self.assertEqual(written, path)
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        self.assertTrue(text.startswith('snapshot_time;carrier;path;provider;unit;value;last_reset'))
        self.assertIn(';cloudy;tokens;800;', text)


class GuiTest(BudgetStandCase):
    async def call(self, name, *args):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async('budget_control', name, *args)

    async def test_room_tab_writes_articles_and_refuses_nonsense(self):
        row = {'provider': 'cloudy', 'unit': 'tokens', 'limit': 5000, 'reset': '', 'through': False}
        answer = await self.call('gui_activity_settings_set', self.room_id, 'budget', {'budgets': [row]}, (), {})
        self.assertEqual(answer, {'budgets': None})
        values = await self.call('gui_activity_settings_get', self.room_id, 'budget', {})
        self.assertEqual([r['article'] for r in values['budgets']['value']], ['cloudy.tokens'])
        bad = {'provider': '', 'unit': 'tokens', 'limit': 5, 'reset': '', 'through': False}
        answer = await self.call('gui_activity_settings_set', self.room_id, 'budget', {'budgets': [bad]}, (), {})
        self.assertIn('additive', answer['budgets'])
        pressure = await self.call('gui_activity_settings_get', self.agent_id, 'budget_pressure', {})
        self.assertEqual(pressure['pressure']['value'][0]['holder'], self.room_id.value)
        self.assertTrue(pressure['pressure']['readonly'])
