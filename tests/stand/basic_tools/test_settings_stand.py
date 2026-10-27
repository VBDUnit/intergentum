# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «настройки и заглушки» (ТЗ 2.6 часть II §1, §2.10, §2.12, §5): `change_language`
через ручку ядра; `read_settings` — текст как есть со штампом; `write_settings` со штампом чтения, устаревший штамп,
битый TOML, неизвестный адресат; новое значение секрета текстом — отказ с подсказкой; `write_secret_setting` — одно
секретное поле, значение не в ответе и не в файле (решение архитектора 27.10, вариант (а)); `run_in_background` — печать нагрузки в свою ленту и рестарт с двойной сверкой; `tool_room` — комната с
корнем-тулом из следующего вызова."""
import os

from tests._support.fixtures import module_state
from tests.stand.basic_tools._support import MODULE, SECRET_OWNER, BasicToolsStandCase, module_set, settings_path

SECRET = 'sk-stand-0x7c8-1992'


class SettingsToolsTest(BasicToolsStandCase):
    async def test_change_language_goes_through_the_kernel_handle(self):
        refused = await self.ok(self.root, 'change_language', (('language', 'klingon'),))
        self.assertIn('refused', refused)
        accepted = await self.ok(self.root, 'change_language', (('language', 'ru'),))
        self.assertIn('after restart', accepted)
        self.assertEqual(self.kernel.config.kernel_config_pending_atomic().get('kernel_language'), 'ru')

    async def test_read_and_write_settings_of_a_module_with_the_stamp(self):
        text = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        self.assertIn('[protected]', text)
        self.assertIn('stamp:', text)
        self.assertNotIn('changed after the system started', text)
        stamp = [line for line in text.splitlines() if line.startswith('stamp:')][0].split(':', 1)[1].strip()
        body = text.split('\n---\n', 1)[0]
        new = body.replace('progress_interval_sec = 10', 'progress_interval_sec = 19')
        self.assertNotEqual(new, body)
        written = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', new), ('expect', stamp)))
        self.assertIn('written', written)
        self.assertIn('wait.progress_interval_sec', written)
        again = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        self.assertIn('progress_interval_sec = 19', again)
        self.assertIn('changed after the system started', again)

    async def test_stale_stamp_bad_toml_and_unknown_target_are_refused(self):
        text = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        stamp = [line for line in text.splitlines() if line.startswith('stamp:')][0].split(':', 1)[1].strip()
        body = text.split('\n---\n', 1)[0]
        with open(settings_path(), 'a', encoding='utf-8') as stream:
            stream.write('\n# touched by the operator\n')
        stale = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', body), ('expect', stamp)))
        self.assertIn('changed since it was read', stale)
        with open(settings_path(), encoding='utf-8') as stream:
            self.assertIn('touched by the operator', stream.read(), 'файл цел')
        broken = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', body + '\n[[[')))
        self.assertIn('not TOML', broken)
        unknown = await self.ok(self.root, 'read_settings', (('target', 'no_such_module'),))
        self.assertIn('refused', unknown)
        kernel = await self.ok(self.root, 'read_settings', (('target', 'kernel'),))
        self.assertIn('refused', kernel, 'у ядра стенда нет файла настроек — честный отказ')
        self.assertTrue(os.path.exists(settings_path()))


class SecretSettingTest(BasicToolsStandCase):
    def secret(self, path):
        return module_state(SECRET_OWNER).CTX.kernel_get_settings_secret_non_atomic(path)

    def owner_file(self):
        with open(os.path.join(module_set(), SECRET_OWNER, 'settings.toml'), encoding='utf-8') as stream:
            return stream.read()

    async def test_registration_hides_the_value_and_needs_a_direct_right(self):
        found = self.tools.kernel_find_tool_atomic('write_secret_setting', False)
        self.assertIsNotNone(found)
        tool = found[0]
        self.assertTrue(dict(tool.meta).get('only_direct_resolution'))
        secrets = {argument.name: argument.secret for argument in tool.arguments}
        self.assertEqual(secrets, {'target': False, 'field': False, 'value': True})

    async def test_writes_one_field_value_never_in_the_answer_or_the_file(self):
        answer = await self.ok(self.root, 'write_secret_setting',
                               (('target', SECRET_OWNER), ('field', 'providers.beta.token'), ('value', SECRET)))
        self.assertIn('written', answer)
        self.assertNotIn(SECRET, answer)
        self.assertNotIn(SECRET, self.owner_file())
        self.assertEqual(self.secret(('providers', 'beta', 'token')), (True, SECRET))
        erased = await self.ok(self.root, 'write_secret_setting',
                               (('target', SECRET_OWNER), ('field', 'providers.beta.token'), ('value', '')))
        self.assertIn('erased', erased)
        self.assertEqual(self.secret(('providers', 'beta', 'token')), (False, None))

    async def test_refusals(self):
        for target, field in ((SECRET_OWNER, 'plain'), (SECRET_OWNER, 'providers..token'), (SECRET_OWNER, ''),
                              ('kernel', 'api_token'), ('no_such_module', 'api_token')):
            with self.subTest(target=target, field=field):
                answer = await self.ok(self.root, 'write_secret_setting',
                                       (('target', target), ('field', field), ('value', SECRET)))
                self.assertIn('refused', answer)
                self.assertNotIn(SECRET, answer)

    async def test_write_settings_refuses_a_secret_in_the_text_and_names_the_tool(self):
        text = await self.ok(self.root, 'read_settings', (('target', SECRET_OWNER),))
        body = text.split('\n---\n', 1)[0]
        new = body.replace('api_token = ""', f'api_token = "{SECRET}"')
        self.assertNotEqual(new, body)
        answer = await self.ok(self.root, 'write_settings', (('target', SECRET_OWNER), ('content', new)))
        self.assertIn('refused', answer)
        self.assertIn('write_secret_setting', answer)
        self.assertNotIn(SECRET, answer)
        self.assertNotIn(SECRET, self.owner_file())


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
