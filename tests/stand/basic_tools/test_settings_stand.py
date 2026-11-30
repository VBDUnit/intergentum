# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «настройки и заглушки» (ТЗ 2.6 часть II §1, §2.10, §2.12, §5; ТЗ
`TZ_kernel_settings_storage_and_timers` §7): `change_language` — копия настроек ядра дверью чтения, язык в ней, запись
дверью записи; `read_settings` — копия настроек YAML-ом: значение, подпись, умолчание у изменённого, класс применения у
ядра, секрет — признаком «задан», не значением; `write_settings` — изменения словарём (YAML «ключ: значение», `null` —
вернуть умолчание), всё — в текущий файл папки настроек, поставка не трогается; неверное значение, неизвестный ключ,
паспорт модуля, секрет значением, не словарь, неизвестный адресат — отказ; `write_secret_setting` — одно секретное
поле, значение не в ответе и не в файлах (решение архитектора 27.10, вариант (а)); `run_in_background` — печать
нагрузки в свою ленту и рестарт с двойной сверкой; `tool_room` — комната с корнем-тулом из следующего вызова."""
import os
import tomllib

from tests._support.fixtures import module_state
from tests.stand.basic_tools._support import MODULE, SECRET_OWNER, BasicToolsStandCase, defaults_path

SECRET = 'sk-stand-0x7c8-1992'
INTERVAL = 'wait.progress_interval_sec'


class _SettingsCase(BasicToolsStandCase):
    def yaml(self, text):
        return self.kernel.kernel_load_yaml_non_atomic(text)

    async def read(self, target):
        return self.yaml(await self.ok(self.root, 'read_settings', (('target', target),)))

    async def write(self, target, changes):
        return await self.ok(self.root, 'write_settings', (('target', target), ('changes', changes)))

    def current(self, name=MODULE):
        path = self.current_path(name)
        if not os.path.exists(path):
            return None
        with open(path, encoding='utf-8') as stream:
            return stream.read()

    @staticmethod
    def defaults(name=MODULE):
        with open(defaults_path(name), encoding='utf-8') as stream:
            return stream.read()


class ChangeLanguageTest(_SettingsCase):
    async def test_language_goes_through_the_kernel_settings_copy(self):
        refused = await self.ok(self.root, 'change_language', (('language', 'klingon'),))
        self.assertIn('refused', refused)
        self.assertIsNone(self.current(None), 'отказ — текущий файл ядра не создан')
        accepted = await self.ok(self.root, 'change_language', (('language', 'ru'),))
        self.assertIn('after restart', accepted)
        self.assertEqual(self.kernel.config.kernel_config_pending_atomic().get('kernel_language'), 'ru')
        self.assertEqual(tomllib.loads(self.current(None)), {'kernel_language': 'ru'}, 'в текущем файле — только изменённое')


class ReadSettingsTest(_SettingsCase):
    async def test_module_settings_as_yaml_with_titles(self):
        answer = await self.read(MODULE)
        self.assertEqual((answer['target'], answer['changed_since_start']), (MODULE, False))
        interval = answer['settings'][INTERVAL]
        self.assertEqual(interval['value'], 10)
        self.assertEqual(interval['title'], 'Wait progress update period, s')
        self.assertIn('help', interval)
        self.assertNotIn('default', interval, 'умолчание — только у изменённого')
        self.assertNotIn('module.name', answer['settings'], 'паспорт модуля — не настройка')

    async def test_kernel_settings_name_the_apply_class(self):
        answer = await self.read('kernel')
        language = answer['settings']['kernel_language']
        self.assertEqual(language['value'], 'auto', 'значение из файлов умолчаний и текущего, не язык процесса стенда')
        self.assertIn(language['apply'], ('live', 'restart', 'fixed'))

    async def test_full_answer_carries_the_whole_markup_for_the_window(self):
        """Письмо gui 28.10, решение владельца (а): `full = true` — вся разметка `#@` на всех языках, умолчание и
        «изменено» у каждого ключа, секции и шапка — окно строит форму по ответу тула."""
        await self.write(MODULE, f'{INTERVAL}: 19\n')
        answer = self.yaml(await self.ok(self.root, 'read_settings', (('target', MODULE), ('full', 'true'))))
        interval = answer['settings'][INTERVAL]
        self.assertEqual(interval['markup']['title'], {'ru': 'Период обновления прогресса ожидания, с',
                                                       'en': 'Wait progress update period, s'})
        self.assertEqual((interval['value'], interval['default'], interval['changed']), (19, 10, True))
        untouched = answer['settings']['wait.restore_grace_sec']
        self.assertEqual((untouched['default'], untouched['changed']), (5, False), 'умолчание — у каждого ключа')
        self.assertNotIn('title', interval, 'подписи — только в разметке, словарём языков')
        self.assertIsInstance(answer['sections'], list, 'секции с разметкой (у базовых тулов её нет — пусто)')
        self.assertIn('header', answer)
        self.assertNotIn('module.name', answer['settings'])
        self.assertEqual(list(answer['settings']), list((await self.read(MODULE))['settings']), 'порядок — как в файле')

    async def test_full_secret_keeps_markup_without_value(self):
        answer = self.yaml(await self.ok(self.root, 'read_settings', (('target', SECRET_OWNER), ('full', 'true'))))
        token = answer['settings']['api_token']
        self.assertEqual((token['secret'], token['markup']['type']), ('not set', 'secret'))
        self.assertNotIn('value', token)
        sections = {section['path']: section['markup'] for section in answer['sections']}
        self.assertEqual(sections['providers']['type'], 'entities', 'секция с разметкой — в списке секций')

    async def test_full_flag_must_be_a_flag(self):
        answer = await self.ok(self.root, 'read_settings', (('target', MODULE), ('full', 'maybe')))
        self.assertIn('refused', answer)

    async def test_unknown_target_is_refused(self):
        answer = await self.ok(self.root, 'read_settings', (('target', 'no_such_module'),))
        self.assertIn('refused', answer)


class WriteSettingsTest(_SettingsCase):
    async def test_changes_go_to_the_current_file_and_the_defaults_stay(self):
        before = self.defaults()
        written = await self.write(MODULE, f'{INTERVAL}: 19\n')
        self.assertIn('written', written)
        self.assertIn(INTERVAL, written)
        self.assertEqual(self.defaults(), before, 'файл поставки ядро не пишет')
        self.assertEqual(tomllib.loads(self.current()), {'wait': {'progress_interval_sec': 19}})
        answer = await self.read(MODULE)
        interval = answer['settings'][INTERVAL]
        self.assertEqual((interval['value'], interval['default'], interval['changed']), (19, 10, True))
        self.assertTrue(answer['changed_since_start'])

    async def test_null_returns_the_default(self):
        await self.write(MODULE, f'{INTERVAL}: 19\nsearch.max_results: 16\n')
        await self.write(MODULE, f'{INTERVAL}: null\n')
        self.assertEqual(tomllib.loads(self.current()), {'search': {'max_results': 16}})
        interval = (await self.read(MODULE))['settings'][INTERVAL]
        self.assertEqual(interval['value'], 10)
        self.assertNotIn('changed', interval)

    async def test_refusals_name_the_key_and_write_nothing(self):
        for changes, word in ((f'{INTERVAL}: abc', INTERVAL), ('wait.no_such_key_0905: 1', 'no_such_key_0905'),
                              ('module.name: other', 'module.name'), ('just text', 'refused'),
                              ('- 1\n- 2', 'refused'), ('', 'refused')):
            with self.subTest(changes=changes):
                answer = await self.write(MODULE, changes)
                self.assertIn('refused', answer)
                self.assertIn(word, answer)
        self.assertIsNone(self.current(), 'ни одно изменение из отказанных не записано')
        unknown = await self.write('no_such_module', f'{INTERVAL}: 19')
        self.assertIn('refused', unknown)

    async def test_a_critical_module_is_not_switched_off_by_the_tool(self):
        """Решение владельца 02.11 (вторая редакция): выключить критический модуль тулом нельзя — без него система
        не живёт; модуль стенда `basic_tools` в табеле критический."""
        for changes in ('module.disabled: true', '"module.disabled": true', f'{INTERVAL}: 19\nmodule.disabled: true',
                        'MODULE.Disabled: true'):
            with self.subTest(changes=changes):
                answer = await self.write(MODULE, changes)
                self.assertFalse(answer.startswith('written'), answer)
                self.assertIn('module.disabled', answer.casefold())
                self.assertIsNone(self.current(), 'ни одно изменение не записано')

    async def test_a_module_is_switched_on_and_a_plain_one_off_by_the_tool(self):
        """Решение владельца 02.11 (вторая редакция): включать модуль тулом можно (окно интерфейса показывает и
        выключенные модули); некритический — можно и выключить."""
        answer = await self.write(SECRET_OWNER, 'module.disabled: true')
        self.assertTrue(answer.startswith('written'), answer)
        self.assertEqual(tomllib.loads(self.current(SECRET_OWNER))['module']['disabled'], True)
        answer = await self.write(SECRET_OWNER, 'module.disabled: false')
        self.assertTrue(answer.startswith('written'), answer)
        self.assertEqual(tomllib.loads(self.current(SECRET_OWNER)).get('module', {}).get('disabled', False), False)
        self.assertFalse((await self.write(MODULE, 'module.disabled: false')).startswith('refused'))

    async def test_one_bad_change_refuses_the_whole_write(self):
        answer = await self.write(MODULE, f'search.max_results: 16\n{INTERVAL}: abc\n')
        self.assertIn('refused', answer)
        self.assertIsNone(self.current())

    async def test_kernel_change_reports_what_waits_for_restart(self):
        answer = await self.write('kernel', 'kernel_language: ru\n')
        self.assertIn('written', answer)
        self.assertIn('kernel_language', answer)
        self.assertEqual(tomllib.loads(self.current(None)), {'kernel_language': 'ru'})


class SecretSettingTest(_SettingsCase):
    def secret(self, path):
        return module_state(SECRET_OWNER).CTX.kernel_get_settings_secret_non_atomic(path)

    def files(self):
        return (self.current(SECRET_OWNER) or '') + self.defaults(SECRET_OWNER)

    async def test_registration_hides_the_value_and_needs_a_direct_right(self):
        found = self.tools.kernel_find_tool_atomic('write_secret_setting', False)
        self.assertIsNotNone(found)
        tool = found[0]
        self.assertTrue(dict(tool.meta).get('only_direct_resolution'))
        secrets = {argument.name: argument.secret for argument in tool.arguments}
        self.assertEqual(secrets, {'target': False, 'field': False, 'value': True, 'binding': False})

    async def test_writes_one_field_value_never_in_the_answer_or_the_files(self):
        answer = await self.ok(self.root, 'write_secret_setting',
                               (('target', SECRET_OWNER), ('field', 'providers.beta.token'), ('value', SECRET)))
        self.assertIn('written', answer)
        self.assertNotIn(SECRET, answer)
        self.assertNotIn(SECRET, self.files())
        self.assertEqual(self.secret(('providers', 'beta', 'token')), (True, SECRET))
        erased = await self.ok(self.root, 'write_secret_setting',
                               (('target', SECRET_OWNER), ('field', 'providers.beta.token'), ('value', '')))
        self.assertIn('erased', erased)
        self.assertEqual(self.secret(('providers', 'beta', 'token')), (False, None))

    async def test_first_key_for_new_provider_with_dotted_name(self):
        await self.write(SECRET_OWNER, 'providers:\n  team.dev:\n    url: https://example.invalid\n')
        field = 'providers."team.dev".token'
        text = await self.ok(self.root, 'write_secret_setting',
                             (('target', SECRET_OWNER), ('field', field), ('value', SECRET)))
        self.assertIn('written', text)
        self.assertEqual(self.secret(('providers', 'team.dev', 'token')), (True, SECRET))
        result = await self.ok(self.root, 'read_settings', (('target', SECRET_OWNER),))
        self.assertEqual(self.yaml(result)['settings']['providers']['secrets']['"team.dev".token'], 'set')
        self.assertNotIn(SECRET, result)
        self.assertNotIn(SECRET, self.files())

    async def test_refusals(self):
        for target, field in ((SECRET_OWNER, 'plain'), (SECRET_OWNER, 'providers..token'), (SECRET_OWNER, ''),
                              ('kernel', 'api_token'), ('no_such_module', 'api_token')):
            with self.subTest(target=target, field=field):
                answer = await self.ok(self.root, 'write_secret_setting',
                                       (('target', target), ('field', field), ('value', SECRET)))
                self.assertIn('refused', answer)
                self.assertNotIn(SECRET, answer)

    async def test_read_settings_shows_only_whether_a_secret_is_set(self):
        await self.ok(self.root, 'write_secret_setting', (('target', SECRET_OWNER), ('field', 'api_token'), ('value', SECRET)))
        text = await self.ok(self.root, 'read_settings', (('target', SECRET_OWNER),))
        self.assertNotIn(SECRET, text)
        answer = self.yaml(text)
        self.assertEqual(answer['settings']['api_token'], {'secret': 'set'})
        providers = answer['settings']['providers']
        self.assertEqual(providers['secrets'], {'alpha.token': 'not set', 'beta.token': 'not set'})
        self.assertEqual(providers['value']['beta']['url'], 'https://beta.invalid')

    async def test_write_settings_refuses_a_secret_value_and_names_the_tool(self):
        answer = await self.write(SECRET_OWNER, f'api_token: {SECRET}\n')
        self.assertIn('refused', answer)
        self.assertIn('write_secret_setting', answer)
        self.assertNotIn(SECRET, answer)
        self.assertNotIn(SECRET, self.files())


class RunInBackgroundTest(BasicToolsStandCase):
    """Тело (арх `run_in_background`, концепт 110 §7.1): нагрузка — эталонный текст вызова генератором ядра в своей
    ленте, отметкой `tool_state`; возврат сразу. Распознавателя на стенде нет — ребёнка не будет, ответ честно говорит
    «пока не запущен». Рестарт с двойной сверкой: живой ребёнок есть — «запущено» с его id; вызов уже в своей ленте —
    повтора нет."""

    def background(self):
        import importlib
        return importlib.import_module('modules.basic_tools.tools.background').run_in_background

    def payload(self):
        from kernel.entities.activity import ToolLaunchParams
        return ToolLaunchParams('instant', (('answer', 'x1992'),))

    async def test_prints_the_payload_call_into_the_own_feed_and_returns_at_once(self):
        body, seen = self.background(), []
        payload = self.payload()

        async def twice():
            first = await body(tool=payload)
            second = await body(tool=payload)                 # рестарт той же активности: вызов уже в ленте
            me = self.tools.kernel_get_current_activity_atomic()
            seen.append((first, second, [(self.text_of(m), 'tool_state' in self.meta_of(m))
                                         for m in me.feed.snapshot_non_atomic().messages]))
            return 'ok'
        self.register(self.kernel, 'twice', twice, (), module=MODULE)    # отметка — от имени модуля, как у его тула
        await self.ok(self.root, 'twice')
        first, second, feed = seen[0]
        call = self.kernel.kernel_generate_tool_call_text_atomic('instant', (('answer', 'x1992'),))
        self.assertEqual([item for item in feed if item[1]], [(call, True)], 'один вызов, отметкой состояния тула')
        self.assertIn('instant', first)
        self.assertIn('not started yet', first)
        self.assertIn('already', second)

    async def test_restart_with_a_live_child_answers_started_with_its_id(self):
        body, seen = self.background(), []
        payload = self.payload()

        async def with_child():
            me = self.tools.kernel_get_current_activity_atomic()
            child = self.launch(self.kernel, me.id, 'waiting')
            text = await body(tool=payload)
            seen.append((child, text, len(me.feed.snapshot_non_atomic().messages)))
            return 'ok'
        self.register(self.kernel, 'with_child', with_child, (), module=MODULE)
        await self.ok(self.root, 'with_child')
        child, text, count = seen[0]
        self.assertIn(child.value, text)
        self.assertIn('started', text)
        self.assertNotIn('not started', text)
        self.open_gate()

    async def test_tool_answer_without_recognizer_is_a_result_not_an_error(self):
        text = await self.ok(self.root, 'run_in_background', (('tool', self.payload()),))
        self.assertIn('instant', text)


class ToolRoomTest(BasicToolsStandCase):
    async def test_tool_room_creates_a_room_whose_root_is_the_wrapped_tool(self):
        from kernel.entities.activity import ToolLaunchParams
        room_id = self.start(self.root, 'tool_room', (('tool', ToolLaunchParams('instant', (('answer', 'inside'),))),))
        info = self.acts.kernel_get_activity_info_atomic(room_id)
        self.assertEqual((info.kind, info.tool_name, info.tool_owner, info.isolation), ('room', 'tool_room', MODULE, 'local'))
        await self.wait_gone(self.kernel, room_id)
        self.assertIn('inside', self._last[room_id] and self.text_of(self._last[room_id]))
