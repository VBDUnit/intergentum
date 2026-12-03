# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, окно настроек (арх gui «Настройки», канон v26.131–v26.133): чтение — тулом `read_settings` с
`full = true` лентой GUI-активности, ответ разобран в форму окна (ключи в порядке файла, путь частями, разметка на всех
языках, умолчание и «изменено»); запись — тулом `write_settings` изменениями, применилось ли — перечитыванием; секрет —
тулом `write_secret_setting`, значение не возвращается ни в каком ответе; неверный ключ — отказ до тула."""
import os
import tomllib

from tests._support.settings import current_settings_path
from tests.stand.gui._support import MODULE, PROBE
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records

FPS = 'stream.fps'


class SettingsWindowCase(ActionsCase):
    def entry(self, shape, key):
        return next(item for item in shape['settings'] if item['key'] == key)

    def current(self, target):
        path = current_settings_path(self.settings_dir, target)
        if not os.path.exists(path):
            return {}
        with open(path, 'rb') as stream:
            return tomllib.load(stream)


class ReadTest(SettingsWindowCase):
    async def test_the_window_gets_the_whole_markup_in_file_order(self):
        result = await self.result_of('read_settings', target=MODULE)
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        shape = result['value']
        self.assertEqual((shape['target'], shape['changed_since_start']), (MODULE, False))
        fps = self.entry(shape, FPS)
        self.assertEqual(fps['path'], ['stream', 'fps'])
        self.assertEqual(fps['markup']['title'], {'ru': 'Кадров в секунду', 'en': 'Frames per second'})
        self.assertEqual((fps['value'], fps['default'], fps['changed']), (10, 10, False))
        keys = [item['key'] for item in shape['settings']]
        self.assertLess(keys.index('server.bind'), keys.index(FPS), 'порядок — как в файле')
        self.assertIn(['stream'], [section['path'] for section in shape['sections']])
        self.assertEqual(shape['header']['title'], {'ru': 'Интерфейс', 'en': 'Interface'})
        self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: read_settings',
                         'чтение — вызов тула лентой GUI-активности')

    def test_module_switch_is_read_only(self):
        """Выключатель модуля тул настроек не пишет (письмо головной 02.11) — окну поле только для чтения."""
        import importlib
        window_shape = importlib.import_module('modules.gui.server.settings_window').window_shape
        shape = window_shape({'target': 'x', 'settings': {
            'module.disabled': {'value': False, 'default': False, 'markup': {'title': {'en': 'Off'}}},
            'stream.fps': {'value': 10, 'default': 10, 'markup': {}}}})
        self.assertTrue(self.entry(shape, 'module.disabled')['markup']['readonly'])
        self.assertNotIn('readonly', self.entry(shape, 'stream.fps')['markup'], 'прочие поля — как были')

    async def test_unknown_target_is_refused(self):
        result = await self.result_of('read_settings', target='no_such_module')
        self.assertEqual(result['status'], 'refused')


class WriteTest(SettingsWindowCase):
    async def test_change_lands_in_the_user_file_and_returns_fresh_settings(self):
        result = await self.result_of('write_settings', target=MODULE, changes=[[FPS, 12]])
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        fps = self.entry(result['value']['settings'], FPS)
        self.assertEqual((fps['value'], fps['changed']), (12, True))
        self.assertEqual(self.current(MODULE).get('stream'), {'fps': 12}, 'в текущем файле пользователя — изменённое')
        back = await self.result_of('write_settings', target=MODULE, changes=[[FPS, None]])
        self.assertEqual(back['status'], 'done', back)
        self.assertFalse(self.entry(back['value']['settings'], FPS)['changed'], 'None — вернуть умолчание')

    async def test_value_out_of_markup_is_not_applied(self):
        result = await self.result_of('write_settings', target=MODULE, changes=[[FPS, 50]])
        self.assertEqual((result['status'], result['reason']), ('refused', 'not_applied'), result)
        self.assertTrue(result['text'], 'текст тула — человеку')
        self.assertEqual(self.entry(result['value']['settings'], FPS)['value'], 10)

    async def test_bad_key_is_refused_before_the_tool(self):
        status, reason, _, _ = await self.intent('write_settings', target=MODULE, changes=[['stream."fps', 1]])
        self.assertEqual((status, reason), ('refused', 'bad_changes'))
        status, reason, _, _ = await self.intent('write_settings', target=MODULE, changes=[])
        self.assertEqual((status, reason), ('refused', 'bad_changes'))


class CatalogTest(SettingsWindowCase):
    async def test_catalog_and_point_edits_keep_independent_fields_and_refuse_a_conflict(self):
        loaded = await self.result_of('read_settings', target=PROBE)
        catalog = loaded['value']['catalogs']['devices']['rows']
        self.assertEqual(catalog['first']['children']['channels']['rows'][0]['id'], 'a.b')
        self.assertEqual(self.entry(loaded['value'], 'channels')['value'], {})
        path = ['channels', 'a.b']

        async def edit(field, before, value):
            return await self.result_of('write_settings', target=PROBE, entity_changes=[
                {'path': [*path, field], 'before': before, 'value': value}])

        result = await edit('rule', '', 'line 1\nline 2')
        self.assertEqual(result['status'], 'done', result)
        result = await edit('enabled', True, False)
        self.assertEqual(result['status'], 'done', result)
        result = await edit('rule', '', 'conflicting edit')
        self.assertEqual((result['status'], result['reason']), ('refused', 'not_applied'), result)
        self.assertEqual(self.current(PROBE)['channels'], {'a.b': {'rule': 'line 1\nline 2', 'enabled': False}})

    async def test_catalog_invalidation_reaches_the_same_settings_notice(self):
        [handler] = self.probe.CATALOG_LISTENERS
        handler(PROBE)
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: any(
            item.fields[2] == 'settings_changed' and item.fields[3] == {'target': PROBE}
            for item in records(bytes(self.stream.body), NOTICE))))


class SecretTest(SettingsWindowCase):
    async def test_secret_is_set_and_cleared_and_never_shown(self):
        before = self.entry((await self.result_of('read_settings', target=PROBE))['value'], 'access.token')
        self.assertEqual((before.get('secret'), before.get('secret_set')), (True, False))
        self.assertNotIn('value', before)
        result = await self.result_of('write_secret_setting', target=PROBE, field='access.token', value='sk-probe-77')
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        entry = self.entry(result['value']['settings'], 'access.token')
        self.assertEqual((entry['secret'], entry['secret_set']), (True, True))
        self.assertNotIn('sk-probe-77', repr(result), 'значение секрета не возвращается')
        self.assertNotIn('sk-probe-77', repr(self.current(PROBE)), 'и в файле пользователя его нет')
        cleared = await self.result_of('write_secret_setting', target=PROBE, field='access.token', value='')
        self.assertEqual(cleared['status'], 'done', cleared)
        self.assertFalse(self.entry(cleared['value']['settings'], 'access.token')['secret_set'])

    async def test_secret_value_through_plain_write_is_not_applied(self):
        result = await self.result_of('write_settings', target=PROBE, changes=[['access.token', 'open']])
        self.assertEqual(result['status'], 'refused', result)


class MessageEditorTest(SettingsWindowCase):
    async def test_editing_mode_reaches_open_and_new_windows_without_inference(self):
        field = 'feed.message_editor_rich'
        self.assertTrue(self.hello_of(self.stream)['message_editor_rich'])
        for value in (False, True):
            write = await self.result_of('write_settings', target=MODULE, changes=[[field, value]])
            self.assertEqual(write['status'], 'done', write)
            self.assertIs(self.entry(write['value']['settings'], field)['value'], value)

            def received():
                return any(item.fields[2] == 'message_editor_rich' and item.fields[3] is value
                           for item in records(bytes(self.stream.body), NOTICE))

            self.assertTrue(await self.wait_for(received))
            self.assertIs(self.hello_of(await self.open_stream())['message_editor_rich'], value)


class KeysTest(SettingsWindowCase):
    async def test_split_key_and_secret_words(self):
        from modules.gui.server.settings_window import secret_flag, split_key
        self.assertEqual(split_key('a.b'), ('a', 'b'))
        self.assertEqual(split_key('"imports.lmstudio".enabled'), ('imports.lmstudio', 'enabled'))
        for bad in ('a..b', '"a', 'a"b', '"a"b'):
            with self.assertRaises(ValueError, msg=bad):
                split_key(bad)
        self.assertEqual((secret_flag('задан'), secret_flag('not set'), secret_flag('?')), (True, False, None))

    async def test_whole_number_for_a_float_setting_goes_as_float(self):
        from modules.gui.server.settings_window import coerced
        shape = {'settings': [{'key': 'a', 'value': 0.5, 'default': 0.5}, {'key': 'b', 'value': 3, 'default': 3}]}
        self.assertIsInstance(coerced(shape, 'a', 1), float)
        self.assertIs(type(coerced(shape, 'b', 1)), int)
        self.assertIs(coerced(shape, 'a', True), True, 'bool — не число')


class EntitiesTest(SettingsWindowCase):
    async def test_entity_write_rules_reach_gui_and_preserve_old_values(self):
        path = current_settings_path(self.settings_dir, PROBE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write('[peers.one]\nurl = "old"\nlegacy = "keep"\n')
        result = await self.result_of('read_settings', target=PROBE)
        self.assertEqual(result['status'], 'done', result)
        peers = self.entry(result['value'], 'peers')
        self.assertTrue(peers['entity_write']['fields']['url'])
        self.assertFalse(peers['entity_write']['other_fields'])
        peers['value']['one']['url'] = 'new'
        written = await self.result_of('write_settings', target=PROBE, changes=[['peers', peers['value']]])
        self.assertEqual(written['status'], 'done', written)
        self.assertEqual(self.current(PROBE)['peers']['one'], {'url': 'new', 'legacy': 'keep'})

    async def test_entity_set_is_written_whole_and_keeps_its_secrets(self):
        """Окно правит набор сущностей целиком; секретное поле в значении набора — пустая строка: «не менять»."""
        result = await self.result_of('write_secret_setting', target=PROBE, field='peers.one.token', value='sk-peer')
        self.assertEqual(result['status'], 'done', result)
        peers = self.entry(result['value']['settings'], 'peers')
        self.assertEqual(peers['secrets'], {'one.token': True})
        value = dict(peers['value'])
        value['one'] = dict(value['one'], url='b')
        value['two'] = {'url': 'c', 'token': ''}
        written = await self.result_of('write_settings', target=PROBE, changes=[['peers', value]])
        self.assertEqual((written['status'], written['reason']), ('done', None), written)
        peers = self.entry(written['value']['settings'], 'peers')
        self.assertEqual((peers['value']['one']['url'], peers['value']['two']['url']), ('b', 'c'))
        self.assertTrue(peers['secrets'].get('one.token'), 'секрет сущности пережил запись набора')

class ProviderSetupTest(SettingsWindowCase):
    WITH_INFERENCE = True
    TABLE = {**SettingsWindowCase.TABLE, 'inference': {'critical': True}}

    async def test_first_key_for_provider_added_through_settings(self):
        target = 'inference'
        shape = (await self.result_of('read_settings', target=target))['value']
        providers = self.entry(shape, 'providers')['value']
        providers['team.cloud'] = {'family': 'OPENAI_CHAT', 'dialect': 'openai', 'placement': 'cloud',
                                   'base_url': 'https://example.invalid/v1', 'default_model': 'example'}
        saved = await self.result_of('write_settings', target=target, changes=[['providers', providers]])
        self.assertEqual(saved['status'], 'done', saved['text'])
        saved = await self.result_of('write_secret_setting', target=target, field='providers."team.cloud".token',
                                     value='offline-example')
        self.assertEqual(saved['status'], 'done', saved['text'])
        flags = self.entry(saved['value']['settings'], 'providers')['secrets']
        self.assertTrue(flags['"team.cloud".token'])
        self.assertNotIn('offline-example', repr(saved))
        self.assertNotIn('offline-example', repr(self.current(target)))

    async def test_rename_copy_and_stale_secret_replacement(self):
        target = 'inference'
        shape = (await self.result_of('read_settings', target=target))['value']
        entry = self.entry(shape, 'providers')
        rows = {**entry['value'], 'team.dev': {'family': 'OPENAI_CHAT', 'base_url': 'https://test.invalid/v1'}}
        saved = await self.result_of('write_settings', target=target, changes=[['providers', rows]])
        self.assertEqual(saved['status'], 'done', saved['text'])
        entry = self.entry(saved['value']['settings'], 'providers')
        key = '"team.dev".token'
        old = entry['bindings'][key]
        async def token(name, binding, value):
            return await self.result_of('write_secret_setting', target=target, field=name,
                                        binding=binding, value=value)
        async def edit(before, after, sources):
            result = await self.result_of('write_settings', target=target, entity_changes=[
                {'path': ['providers'], 'before': before, 'value': after, 'sources': sources}])
            self.assertEqual(result['status'], 'done', result['text'])
            return self.entry(result['value']['settings'], 'providers')

        written = await token('providers.' + key, old, 'first-example')
        self.assertEqual(written['status'], 'done', written['text'])
        moved = dict(rows)
        moved['renamed'] = moved.pop('team.dev')
        moved['duplicate'] = dict(moved['renamed'])
        entry = await edit(rows, moved, {'renamed': 'team.dev', 'duplicate': None})
        self.assertTrue(entry['secrets']['renamed.token'])
        self.assertFalse(entry['secrets']['duplicate.token'])
        new = {**moved, 'team.dev': dict(moved['renamed'])}
        entry = await edit(moved, new, {'team.dev': None})
        self.assertFalse(entry['secrets'][key])
        self.assertEqual((await token('providers.' + key, entry['bindings'][key], 'next-example'))['status'], 'done')
        stale = await token('providers.' + key, old, 'stale-example')
        self.assertEqual(stale['status'], 'refused')
        self.assertNotIn('stale-example', repr(stale))
