# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: щелчки в дереве файлов — модулям, подписанным на них (`.gui/files_tree.toml`), и пульт
«открой мою вкладку» (`action.open_custom_tab` → окну личное `custom_tab_open`) (решения владельца 30.10)."""
from tests.stand.gui._support import PROBE
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records

REC = {'id': 12, 'kind': 'd', 'name': 'rec-1402', 'sealed': True, 'cut': False, 'names': ['/work', 'recordings', 'rec-1402']}


class FilesTreeTest(ActionsCase):
    def notices(self, kind):
        return [r.fields[3] for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == kind]

    def clicks(self):
        return self.probe.TREE_CLICKS

    async def test_scan_finds_the_subscription(self):
        await self.wait_for(lambda: self.state.CONTRIBUTIONS is not None, 5)
        self.assertIn(PROBE, self.state.CONTRIBUTIONS.tree_clicks)

    async def test_click_reaches_the_module_and_opens_its_tab_in_this_window(self):
        self.assertEqual(await self.done('files_tree_click', click='click', **REC), {})
        self.assertTrue(await self.wait_for(lambda: self.clicks(), 5), 'модуль получил щелчок')
        entry, click, context = self.clicks()[0]
        self.assertEqual((entry['id'], entry['name'], entry['sealed'], entry['names'], click),
                         (12, 'rec-1402', True, ['/work', 'recordings', 'rec-1402'], 'click'))
        self.assertEqual(context['session'], self.session)
        self.assertTrue(await self.wait_for(lambda: self.notices('custom_tab_open'), 5), 'окну — «открой вкладку»')
        self.assertEqual(self.notices('custom_tab_open')[0], {'id': f'{PROBE}.counter',
                                                             'data': {'recording': 'rec-1402', 'play': False}})

    async def test_double_click_is_its_own_kind(self):
        await self.done('files_tree_click', click='double', **REC)
        self.assertTrue(await self.wait_for(lambda: self.notices('custom_tab_open'), 5))
        self.assertEqual(self.clicks()[0][1], 'double')
        self.assertTrue(self.notices('custom_tab_open')[0]['data']['play'])

    async def test_plain_entry_does_not_open_anything(self):
        await self.done('files_tree_click', click='click', **dict(REC, name='notes.md', kind='f', sealed=False))
        self.assertTrue(await self.wait_for(lambda: self.clicks(), 5))
        self.assertFalse(self.notices('custom_tab_open'))

    async def test_module_failure_and_foreign_tab_are_warnings_not_answers(self):
        for name in ('boom', 'ghost'):
            self.assertEqual(await self.done('files_tree_click', click='click', **dict(REC, name=name, sealed=False)), {})
        failed = lambda: self.notifications(self.kernel, code='gui.files_tree_click_failed')
        self.assertTrue(await self.wait_for(lambda: len(failed()) >= 2, 5), 'падение модуля и чужая вкладка — оповещения')
        self.assertFalse(self.notices('custom_tab_open'))

    async def test_bad_arguments_are_refused(self):
        for bad in ({'click': 'triple'}, {'id': 'x'}, {'kind': 'q'}, {'names': 'a/b'}):
            status, reason, _, _ = await self.intent('files_tree_click', **{**REC, 'click': 'click', **bad})
            self.assertEqual((status, reason), ('refused', 'bad_command'), bad)
