# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: щелчки в дереве файлов — модулям, подписанным на них (`.gui/files_tree.toml`), пульт
«открой мою вкладку» (`action.open_custom_tab` → окну личное `custom_tab_open`) и меню записи дерева
(`.gui/files_menu/`, «копировать как путь», «показать в проводнике») (решения владельца 30.10)."""
from tests.stand.gui._support import PROBE
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records

REC = {'id': 12, 'kind': 'd', 'name': 'rec-1402', 'sealed': True, 'cut': False, 'names': ['/work', 'recordings', 'rec-1402']}


class FilesTreeCase(ActionsCase):
    def notices(self, kind):
        return [r.fields[3] for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == kind]

    def clicks(self):
        return self.probe.TREE_CLICKS


class FilesTreeTest(FilesTreeCase):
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


class FilesMenuTest(FilesTreeCase):
    """Меню записи дерева (`.gui/files_menu/`, решение владельца 30.10): та же механика, что у меню активности."""

    async def test_groups_state_and_click(self):
        groups = (await self.done('files_menu_groups'))['groups']
        probe = next(g for g in groups if g['module'] == PROBE)
        self.assertEqual([(i.get('id'), i.get('for')) for i in probe['items']],
                         [('probe_file', ['file']), (None, None), ('probe_dir', ['dir', 'workdir'])])
        self.assertEqual(await self.done('files_menu_state', modules=[{'module': PROBE, 'items': ['probe_dir']}], **REC), {})
        self.assertTrue(await self.wait_for(lambda: self.notices('files_menu_state'), 5), 'ответ модуля — уведомлением')
        answer = self.notices('files_menu_state')[0]
        self.assertEqual((answer['entry'], answer['module'], answer['items']['probe_dir']['visible']), (12, PROBE, True))
        self.assertEqual(self.probe.FILES_MENU[0][1]['path'], None, 'модуля файлов на стенде нет — пути нет')
        value = await self.done('files_menu_click', module=PROBE, item='probe_dir', **REC)
        self.assertEqual(value, {'error': 'probe refuses folders'})
        self.assertTrue(await self.wait_for(lambda: self.notices('custom_tab_open'), 5), 'пульт меню открыл вкладку')
        status, reason, _, _ = await self.intent('files_menu_click', module=PROBE, item='nope', **REC)
        self.assertEqual((status, reason), ('refused', 'no_function'))
        import importlib
        rows = importlib.import_module('modules.gui.journal').entries()
        self.assertEqual([(r['kind'], r['module'], r['item'], r['entry'], r['error']) for r in rows][-1:],
                         [('files_menu', PROBE, 'probe_dir', 12, 'probe refuses folders')], 'нажатие — в журнал')

    async def test_path_and_reveal_without_the_files_module(self):
        status, reason, _, _ = await self.intent('fs_path', id=12)
        self.assertEqual((status, reason), ('refused', 'not_found'), 'путь знает только модуль файлов')
        status, reason, _, _ = await self.intent('fs_reveal', id=12)
        self.assertIn(reason, ('unavailable', 'not_found'))

    async def test_reveal_only_for_a_window_on_this_machine(self):
        """«Показать в проводнике» решает адрес клиента запроса, а не то, что слушает сервер."""
        import importlib
        local = importlib.import_module('modules.gui.server.reveal').local
        self.assertEqual([local(a) for a in ('127.0.0.1', '127.5.0.1', '::1', '[::1]', '::ffff:127.0.0.1')], [True] * 5)
        self.assertEqual([local(a) for a in ('192.168.1.5', '10.0.0.1', '::ffff:192.168.1.5', '', None)], [False] * 5)
        from tests.stand.gui.test_commands_stand import command, reply_of
        headers = {'X-Token': self.token, 'X-Session': self.session}
        response = await self.request('POST', '/api/command', headers, command(901, 'fs_reveal', {'id': 12}),
                                      client=('192.168.1.5', 50000))
        self.assertEqual(reply_of(response)[1:3], ('refused', 'unavailable'), 'окно из сети — пункта нет')

    def test_copied_path_is_native_on_windows(self):
        """Путь модуля файлов — целиком с `/` (письмо модуля файлов 02.11); человеку на Windows — с `\\`."""
        import importlib
        import unittest.mock
        menu = importlib.import_module('modules.gui.server.files_menu')
        with unittest.mock.patch.object(menu.reveal, 'system', return_value='Windows'):
            self.assertEqual(menu.native_path(None, 'C:/Users/u/W/rec'), 'C:\\Users\\u\\W\\rec')
        with unittest.mock.patch.object(menu.reveal, 'system', return_value='Linux'):
            self.assertEqual(menu.native_path(None, '/home/u/w'), '/home/u/w')

    def test_file_manager_commands_per_system(self):
        import importlib
        commands_for = importlib.import_module('modules.gui.server.reveal').commands_for
        self.assertEqual(commands_for('Windows', 'C:\\w\\a.txt', False), [(['explorer', '/select,', 'C:\\w\\a.txt'], False)])
        # путь модуля файлов бывает смешанным: корень рабочей папки с «/», части через os.sep (Б-36)
        self.assertEqual(commands_for('Windows', 'C:/Users/u/Documents/W\\rec\\flask', True)[0][0],
                         ['explorer', '/select,', 'C:\\Users\\u\\Documents\\W\\rec\\flask'])
        self.assertEqual(commands_for('Darwin', '/w/a b.txt', False), [(['open', '-R', '/w/a b.txt'], True)])
        linux = commands_for('Linux', '/w/a b.txt', False)
        self.assertEqual((linux[0][0][0], linux[0][0][-2], linux[1][0]), ('gdbus', "['file:///w/a%20b.txt']", ['xdg-open', '/w']))
        self.assertEqual(commands_for('Linux', '/w/dir', True)[1][0], ['xdg-open', '/w/dir'])
