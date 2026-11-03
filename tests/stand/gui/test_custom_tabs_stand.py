# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: вкладки модулей (`.gui/custom_tabs/<имя>/`, решение владельца 29.10).

Скан (вкладка без `view.js` негодна), реестр в `hello` с признаком «доверенный — в странице», исходник `view.js` под
токеном; действие на вкладке — намерение `custom_tab_call` → публичная функция модуля `gui_custom_tab_call` с контекстом
и пультом; модель вкладки — состояние модуля в кадрах: I — целиком, P — только изменения после прошлого кадра
контекста захвата."""
from kernel.snapshots import records as frame_records
from kernel.snapshots.settings import CaptureSettings
from tests.stand.gui._support import PROBE, as_module
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records


class CustomTabsTest(ActionsCase):
    def hello(self):
        return records(bytes(self.stream.body), NOTICE)[0].fields[3]

    def capture(self):
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings())
        self.addCleanup(self.release, context)
        return context

    def release(self, context):
        with as_module('tester'):
            self.kernel.snapshots.kernel_release_capture_context_atomic(context)

    @staticmethod
    def probe_state(frame):
        found = [record.fields[3] for record in frame.records
                 if record.label == frame_records.LABEL_MODULE_STATE and record.fields[1] == PROBE]
        return found[0] if found else None

    async def test_tab_is_scanned_and_announced_in_hello(self):
        tabs = {tab.id: tab for tab in self.state.CONTRIBUTIONS.custom_tabs}
        self.assertIn(f'{PROBE}.counter', tabs)
        self.assertNotIn(f'{PROBE}.no_view', tabs, 'без view.js вкладки нет')
        self.assertTrue(any(n.payload.get('file') == 'custom_tabs/no_view'
                            for n in self.notifications(self.kernel, code='gui.gui_file_invalid')))
        entry = next(item for item in self.hello()['custom_tabs'] if item['id'] == f'{PROBE}.counter')
        self.assertEqual((entry['module'], entry['tab'], entry['title'], entry['order'], entry['color'], entry['icon_type']),
                         (PROBE, 'counter', {'ru': 'Счётчик', 'en': 'Counter'}, 3, '#4a90d9', 'image/svg+xml'))
        self.assertFalse(entry['native'], 'пробника нет в [views].trusted — песочница')
        self.assertEqual([(item['name'], item['icon_type']) for item in entry['icons']], [('hot', 'image/svg+xml')])
        self.assertFalse(entry['badge'], 'badge.js есть, но модуль не доверенный — вид кнопки не меняется')
        self.assertTrue(tabs[f'{PROBE}.counter'].badge)

    async def test_badge_is_served_under_the_token_only_where_it_is(self):
        response = await self.request('GET', f'/api/custom_tab/{PROBE}.counter/badge', {'X-Token': self.token})
        self.assertEqual(response.status, 200)
        self.assertIn(b'export function icon', response.body)
        anonymous = await self.request('GET', f'/api/custom_tab/{PROBE}.counter/badge', {})
        self.assertEqual(anonymous.status, 401)
        view = await self.request('GET', f'/api/tool_view/{PROBE}.x/badge', {'X-Token': self.token})
        self.assertEqual(view.status, 404)

    async def test_source_is_served_under_the_token(self):
        response = await self.request('GET', f'/api/custom_tab/{PROBE}.counter/source', {'X-Token': self.token})
        self.assertEqual(response.status, 200)
        self.assertIn(b'export function mount', response.body)
        missing = await self.request('GET', '/api/custom_tab/nope.tab/source', {'X-Token': self.token})
        self.assertEqual(missing.status, 404)
        anonymous = await self.request('GET', f'/api/custom_tab/{PROBE}.counter/source', {})
        self.assertEqual(anonymous.status, 401)

    async def test_call_reaches_the_module_with_context_and_its_answer_comes_back(self):
        value = await self.done('custom_tab_call', module=PROBE, tab='counter', op='press', args=None, language='ru')
        self.assertEqual(value, {'value': {'presses': 1}})
        tab, op, args, context = self.probe.TAB_CALLS[-1]
        self.assertEqual((tab, op, args), ('counter', 'press', None))
        self.assertEqual((context['gui'], context['session'], context['language']),
                         (self.activity_id.value, self.session, 'ru'))

    async def test_call_acts_through_the_remote_control(self):
        value = await self.done('custom_tab_call', module=PROBE, tab='counter', op='say',
                                args={'target': self.agent_id.value})
        self.assertEqual(value, {'value': 'done'})
        self.assertIn('said by tab', ''.join(self.texts_of(self.agent_id)))

    async def test_refusals(self):
        status, reason, _, _ = await self.intent('custom_tab_call', module=PROBE, tab='nope', op='press')
        self.assertEqual((status, reason), ('refused', 'no_tab'))
        status, reason, _, _ = await self.intent('custom_tab_call', module=PROBE, tab='counter', op='')
        self.assertEqual((status, reason), ('refused', 'bad_command'))
        status, reason, text, _ = await self.intent('custom_tab_call', module=PROBE, tab='counter', op='boom')
        self.assertEqual((status, reason), ('refused', 'failed'))
        self.assertIn('probe tab broke', text)
        self.assertTrue(self.notifications(self.kernel, code='gui.custom_tab_call_failed'))

    async def test_model_goes_whole_in_i_and_only_changes_in_p(self):
        context = self.capture()
        frame = context.capture_frame()
        self.assertEqual(self.probe_state(frame)['model'], {'value': 0})
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='set', args={'key': 'value', 'value': 37})
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='press')
        frame = await context.try_capture_p_frame_async()
        self.assertEqual(self.probe_state(frame)['set'], {'value': 37, 'presses': 1})
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='press')
        frame = await context.try_capture_p_frame_async()
        self.assertEqual(self.probe_state(frame)['set'], {'presses': 2}, 'P — только изменённое после прошлого кадра')
        frame = await context.try_capture_p_frame_async()
        self.assertIsNone(frame and self.probe_state(frame), 'ничего не менялось — записи нет')


class TabDownloadTest(ActionsCase):
    """Файл из вкладки (письмо рекордера 02.11): ответ модуля описывает файл → одноразовая ссылка → поток окнами."""

    async def link(self, **args):
        return await self.done('custom_tab_download', module=PROBE, tab='counter', op='file', args=args)

    async def test_file_streams_by_windows_with_attachment_name(self):
        size = 200 * 1024                                     # больше трёх окон чтения
        link = await self.link(size=size, name='запись 1.tar.xz')
        self.assertEqual((link['name'], link['size']), ('запись 1.tar.xz', size))
        response = await self.request('GET', link['url'] + '?token=' + self.token)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, bytes(i % 251 for i in range(size)))
        self.assertEqual(response.headers['content-type'], 'application/x-xz')
        self.assertIn("filename*=UTF-8''%D0%B7%D0%B0%D0%BF%D0%B8%D1%81%D1%8C%201.tar.xz",
                      response.headers['content-disposition'])
        again = await self.request('GET', link['url'] + '?token=' + self.token)
        self.assertEqual(again.status, 404, 'ссылка одноразовая')

    async def test_link_needs_the_token(self):
        link = await self.link(size=10)
        self.assertEqual((await self.request('GET', link['url'])).status, 401)

    async def test_answer_without_file_is_refused(self):
        status, reason, _, _ = await self.intent('custom_tab_download', module=PROBE, tab='counter', op='not_a_file')
        self.assertEqual((status, reason), ('refused', 'failed'))

    async def test_failure_midway_breaks_the_connection(self):
        link = await self.link(size=200 * 1024, kind='broken')
        exchange = self.send('GET', link['url'] + '?token=' + self.token)
        self.assertTrue(await self.wait_for(lambda: exchange.finished.is_set() or exchange.closed_by_server))
        self.assertTrue(exchange.closed_by_server, 'файл не целый — соединение рвётся, а не кончается тихо')
        self.assertTrue(self.notifications(self.kernel, code='gui.custom_tab_download_failed'))
