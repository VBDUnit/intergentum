# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э1 (ТЗ gui §17): тул `launch_gui` — регистрация, старт и ссылка с паролем, браузер, отказы
по аргументам и занятому порту, остановка, пользователи, пер-туловая тройка и рестарт после вливания снимка."""
import re

from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import OUTCOME_RESULT
from tests.stand.gui._support import MODULE, GuiStandCase, as_module

TOKEN = re.compile(r'^[a-z0-9]{3,}-[abcdefghjkmnpqrstuvwxyz23456789]{2}[@$*~_][abcdefghjkmnpqrstuvwxyz23456789]{3}$')


class RegistrationTest(GuiStandCase):
    async def test_launch_gui_registration(self):
        with as_module(MODULE):
            info = self.kernel.tools.kernel_get_tool_info_atomic('launch_gui')
        self.assertEqual((info.group, info.external, info.required, info.default_timeout, info.owner),
                         ('gui', True, False, 0, MODULE))
        self.assertIs(dict(info.meta)['only_direct_resolution'], True)
        self.assertTrue(info.describe('ru') and info.describe('en'))
        arguments = {argument.name: argument for argument in info.arguments}
        self.assertEqual((arguments['port'].default, arguments['bind'].default, arguments['open_browser'].default),
                         ('8080', '127.0.0.1', 'true'))
        self.assertTrue(arguments['users'].secret)
        self.assertTrue(all(argument.optional for argument in info.arguments))


class StartTest(GuiStandCase):
    async def test_start_prints_link_with_token_and_opens_browser(self):
        activity_id, link = await self.gui_up()
        token = self.token_of(activity_id)
        self.assertRegex(token, TOKEN)
        self.assertIn(f'http://127.0.0.1:8080/?token={token}', link)
        self.assertEqual(self.browser_calls, [f'http://127.0.0.1:8080/?token={token}'])
        self.assertEqual(len(self.notifications(self.kernel, code='gui.started')), 1)
        self.assertEqual(self.notifications(self.kernel, code='gui.insecure_bind'), ())

    async def test_tokens_differ_between_launches(self):
        first, _ = await self.gui_up(('open_browser', 'false'), port=8081)
        second, _ = await self.gui_up(('open_browser', 'false'), port=8082)
        self.assertNotEqual(self.token_of(first), self.token_of(second))
        self.assertEqual(self.browser_calls, [])

    async def test_network_bind_warns_and_hints(self):
        _, link = await self.gui_up(('bind', '0.0.0.0'), ('open_browser', 'false'))
        self.assertEqual(len(self.notifications(self.kernel, code='gui.insecure_bind')), 1)
        self.assertEqual(len(link.splitlines()), 2, 'подсказка про адрес машины в сети')

    async def test_browser_failure_is_a_warning_not_an_error(self):
        self.BROWSER_OPENS = False
        activity_id, last = await self.gui_up()
        await self.wait_for(lambda: self.notifications(self.kernel, code='gui.browser_failed'))
        self.assertEqual(len(self.notifications(self.kernel, code='gui.browser_failed')), 1)
        await self.wait_for(lambda: len(self.texts(self.kernel, activity_id)) == 3)
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity_id), 'сервер живёт')


class RefusalTest(GuiStandCase):
    async def test_bad_arguments_are_refused_by_text(self):
        for arguments, needle in (((('port', 'abc'),), 'abc'), ((('port', '70000'),), '70000'),
                                  ((('open_browser', 'maybe'),), 'maybe'), ((('tls_cert', 'a.pem'),), 'tls'),
                                  ((('users', '- name: a'),), 'users')):
            with self.subTest(arguments):
                answers = []
                self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic',
                               lambda payload: answers.append(payload), module=f'answers-{needle}')
                finished = await self.run_tool(self.kernel, self.root, 'launch_gui', arguments)
                self.assertEqual(finished.outcome, OUTCOME_RESULT)
                texts = [self.text_of(p.last_message) for p in answers
                         if p.activity_id == finished.activity_id and p.last_message is not None]
                self.assertTrue(texts and needle in texts[-1], texts)
        self.assertEqual(self.wire.LISTENERS, {}, 'слушатель не поднят ни разу')

    async def test_busy_port_is_refused_by_text(self):
        self.wire.BUSY.add(8080)
        answers = []
        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', lambda payload: answers.append(payload),
                       module='answers')
        finished = await self.run_tool(self.kernel, self.root, 'launch_gui', ())
        self.assertEqual(finished.outcome, OUTCOME_RESULT)
        text = [self.text_of(p.last_message) for p in answers if p.activity_id == finished.activity_id][-1]
        self.assertIn('8080', text)
        self.assertEqual(self.browser_calls, [])
        self.assertEqual(self.notifications(self.kernel, code='gui.started'), ())

    @staticmethod
    def text_of(message):
        return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


class StopTest(GuiStandCase):
    async def test_cancel_closes_listener(self):
        activity_id, _ = await self.gui_up(('open_browser', 'false'))
        with as_module('tester'):
            await self.kernel.activities.kernel_delete_activity_async(activity_id, cancel=True)
        await self.wait_gone(self.kernel, activity_id)
        self.assertTrue(await self.wait_for(lambda: 8080 not in self.wire.LISTENERS))
        self.assertEqual(len(self.notifications(self.kernel, code='gui.stopped')), 1)
        self.assertEqual(self.state.SERVERS.size(), 0)
        self.assert_no_warnings(self.kernel)


class UsersTest(GuiStandCase):
    async def test_named_users_replace_auto_token(self):
        users = '- name: alice\n  token: alice-secret\n- name: bob\n  token: bob-secret\n'
        activity_id, link = await self.gui_up(('users', users), ('open_browser', 'false'))
        self.assertEqual(self.token_of(activity_id), '', 'автотокена нет')
        self.assertIn('alice, bob', link)
        self.assertNotIn('alice-secret', ''.join(self.texts(self.kernel, activity_id)), 'токены в ленту не попали')
        self.assertEqual((await self.request('GET', '/api/none', {'X-Token': 'bob-secret'})).status, 404)
        self.assertEqual((await self.request('GET', '/api/none', {'X-Token': 'nobody'})).status, 401)


class SnapshotTest(GuiStandCase):
    async def test_tool_state_is_the_config(self):
        activity_id, _ = await self.gui_up(('open_browser', 'false'))
        with as_module(MODULE):
            activity = self.kernel.activities.kernel_get_activity_atomic(activity_id)
        main = __import__('modules.gui.main', fromlist=['main'])
        value = main.get_tool_i_state(None, None, activity)
        self.assertEqual((value['port'], value['bind'], value['auto_token']), (8080, '127.0.0.1',
                                                                             self.token_of(activity_id)))
        self.assertIsNone(main.get_tool_p_state(None, None, activity, value, []))

    async def test_restart_after_reload_keeps_token_and_does_not_reopen_browser(self):
        activity_id, _ = await self.gui_up()
        token = self.token_of(activity_id)
        feed_before = self.texts(self.kernel, activity_id)
        with as_module(MODULE):
            activity = self.kernel.activities.kernel_get_activity_atomic(activity_id)
            activity.meta.try_delete(AREA_GLOBAL, 'inference.hide_from')   # снимок до появления метки в GUI
        frame = self.snapshot_i(self.kernel)
        outcome = await self.load_world(self.kernel, frame)
        self.assertEqual(outcome.bodies, 1, 'тело интерфейса воскрешено')
        # Прежний сервер того же исполнения гаснет, новый поднимается — ждём второй старт (не прежний живой сервер).
        ok = await self.wait_for(lambda: len(self.notifications(self.kernel, code='gui.started')) == 2
                                 and len(self.notifications(self.kernel, code='gui.stopped')) == 1)
        self.assertTrue(ok, 'сервер поднят заново')
        with as_module(MODULE):
            activity = self.kernel.activities.kernel_get_activity_atomic(activity_id)
            self.assertIs(activity.meta.find_visible('inference.hide_from')[1], True)
        self.assertEqual(self.token_of(activity_id), token)
        self.assertEqual(len(self.browser_calls), 1, 'браузер повторно не открыт')
        self.assertEqual(self.texts(self.kernel, activity_id), feed_before, 'ссылка повторно не напечатана')
        response = await self.request('GET', f'/api/none?token={token}')
        self.assertEqual(response.status, 404, 'старый токен работает')


class ReseatTest(GuiStandCase):
    """Запись другого запуска (письмо рекордера 03.11, решения владельца 03.11–04.11): в кадре — GUI-активность того
    запуска с её токеном; после загрузки окно садится на неё, а сервер поднимается живым конфигом окна (`reseat.py`)."""

    async def other_run(self):
        """Запуск A с окном → кадр; A гаснет, запуск B с окном (другой id GUI, другой токен) — как после перезапуска."""
        old_id, _ = await self.gui_up(('open_browser', 'false'))
        old_token = self.token_of(old_id)
        frame = self.snapshot_i(self.kernel)
        with as_module('tester'):
            await self.kernel.activities.kernel_delete_activity_async(old_id, cancel=True)
        await self.wait_gone(self.kernel, old_id)
        self.assertTrue(await self.wait_for(lambda: 8080 not in self.wire.LISTENERS))
        new_id, _ = await self.gui_up(('open_browser', 'false'))
        new_token = self.token_of(new_id)
        self.assertNotEqual(old_token, new_token)
        return old_id, old_token, new_id, new_token, frame

    async def test_window_keeps_its_token_and_sits_on_the_recorded_gui(self):
        old_id, old_token, new_id, new_token, frame = await self.other_run()
        outcome = await self.load_world(self.kernel, frame)
        self.assertEqual(outcome.bodies, 1, 'тело интерфейса записи воскрешено')
        ok = await self.wait_for(lambda: self.state.SERVERS.try_get(old_id)[0] and 8080 in self.wire.LISTENERS)
        self.assertTrue(ok, 'GUI-активность записи подняла сервер')
        self.assertEqual(self.token_of(old_id), new_token, 'живой токен окна, а не токен кадра')
        self.assertEqual((await self.request('GET', f'/api/none?token={new_token}')).status, 404, 'окно пускают')
        self.assertEqual((await self.request('GET', f'/api/none?token={old_token}')).status, 401, 'токен кадра — нет')
        self.assertFalse(self.state.SERVERS.try_get(new_id)[0], 'прежняя GUI-активность ушла вместе с миром')
        self.assertEqual(self.state.SEATS.size(), 0, 'место взято')

    async def test_same_run_reload_is_unchanged(self):
        activity_id, _ = await self.gui_up(('open_browser', 'false'))
        token = self.token_of(activity_id)
        await self.load_world(self.kernel, self.snapshot_i(self.kernel))
        ok = await self.wait_for(lambda: len(self.notifications(self.kernel, code='gui.started')) == 2)
        self.assertTrue(ok)
        self.assertEqual(self.token_of(activity_id), token)
