# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизнь серверов (концепт «А если авария»; арх «Менеджер серверов», «Аварии»; ТЗ модуля §5): падение сервера при
вызове — ошибка активности с честным «сервер MCP упал» и хвостом stderr; следующий вызов поднимает сервер заново;
отмена и таймаут вызова — `notifications/cancelled` серверу; остановка модуля снимает процессы (и упрямые — деревом);
выгрузка без автоснятий; пер-туловая тройка — обрыв."""
import importlib
import os

from tests.stand.mcp_tools._support import STAND_DEADLINE, McpStandCase, server_entry

SERVER_DOWN = 'mcp_tools.server_down'


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f'/proc/{pid}/stat', encoding='ascii') as stream:
            return stream.read().split(') ', 1)[1][0] != 'Z'        # зомби — уже мёртв, ждёт уборки
    except OSError:
        return True


class LifecycleTest(McpStandCase):
    OVERRIDES = {('stdio', 'kill_grace_sec'): 1}
    SETTINGS_TAIL = '\n[tool_timeouts]\nslow = 1\n'

    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    def manager(self):
        return importlib.import_module('modules.mcp_tools.state').MANAGER

    def pid(self):
        return self.manager().record('ref').connection.transport.pid

    async def test_crash_is_an_error_and_the_next_call_lifts_the_server(self):
        first = self.pid()
        finished, texts, _ = await self.call('crash')
        self.assertEqual(finished.outcome, 'error')
        self.assertIn('MCP server ref is down', finished.error_text)
        self.assertIn('boom: crash requested', finished.error_text, 'хвост stderr — агенту')
        self.assertEqual(finished.error_code, SERVER_DOWN, 'штатный отказ тела со своим кодом')
        codes = [n.code for n in self.notifications(self.kernel)]
        self.assertEqual(codes.count(SERVER_DOWN), 1, 'одно падение при вызове — одно оповещение')
        self.assertNotIn('errors.reported', codes, 'падение чужого сервера — не поломка модуля')
        finished, texts, _ = await self.call('echo', text='again')
        self.assertEqual((finished.outcome, texts[-1]), ('result', 'again'), 'подъём при вызове')
        self.assertNotEqual(self.pid(), first)
        self.assertTrue(await self.wait_for(lambda: not _alive(first), STAND_DEADLINE), 'упавший процесс прибран')

    async def test_cancel_sends_cancelled_to_the_server(self):
        launched = self.launch(self.kernel, self.root, 'slow', (('seconds', '30'),))
        await self.wait_for(lambda: any(m.get('method') == 'tools/call' for m in self.received()))
        await self.kernel.activities.kernel_delete_activity_async(launched, cancel=True)
        ok = await self.wait_for(lambda: any(m.get('method') == 'notifications/cancelled' for m in self.received()))
        self.assertTrue(ok, 'серверу ушла отмена')
        call = [m for m in self.received() if m.get('method') == 'tools/call'][0]
        cancelled = [m for m in self.received() if m.get('method') == 'notifications/cancelled'][0]
        self.assertEqual(cancelled['params']['requestId'], call['id'])
        finished, texts, _ = await self.call('echo', text='still alive')
        self.assertEqual(texts[-1], 'still alive', 'сервер жив после отмены')

    async def test_timeout_cancels_the_call(self):
        finished, _, _ = await self.call('slow', seconds='30')
        self.assertEqual((finished.outcome, finished.stop_reason), ('stopped', 'timeout'))
        ok = await self.wait_for(lambda: any(m.get('method') == 'notifications/cancelled' for m in self.received()))
        self.assertTrue(ok)

    async def test_shutdown_stops_the_server(self):
        pid = self.pid()
        await self.kernel.kernel_shutdown_async(0)
        self.assertTrue(await self.wait_for(lambda: not _alive(pid), STAND_DEADLINE))
        codes = [n.code for n in self.notifications(self.kernel)]
        self.assertNotIn('modules.registration_auto_removed', codes)
        self.assertNotIn(SERVER_DOWN, codes, 'штатная остановка — не падение')

    async def test_restore_cascade(self):
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        from kernel.tools import RestoredBodyError
        from tests.stand.mcp_tools._support import as_module
        main = importlib.import_module('modules.mcp_tools.main')
        snapshot = importlib.import_module('modules.mcp_tools.snapshot')
        state = importlib.import_module('modules.mcp_tools.state')
        meta = dict(self.tool('echo').meta)
        self.assertEqual(snapshot.fate(meta, state.SETTINGS), 'restart', 'readOnlyHint — рестарт')
        self.assertEqual(snapshot.fate(dict(self.tool('add').meta), state.SETTINGS), 'abort', 'без аннотаций — обрыв')
        self.assertEqual(snapshot.fate(None, state.SETTINGS), 'abort', 'аватара нет — обрыв')
        state.SETTINGS.tools.restore['ref'] = {'echo': 'abort', 'add': 'restart'}
        state.SETTINGS.tools.trust_annotations = False
        try:
            self.assertEqual(snapshot.fate(meta, state.SETTINGS), 'abort', 'точечная настройка сильнее аннотаций')
            self.assertEqual(snapshot.fate(dict(self.tool('add').meta), state.SETTINGS), 'restart')
        finally:
            state.SETTINGS.tools.restore.clear()
            state.SETTINGS.tools.trust_annotations = True
        ctx = state.CTX
        activity = type('Activity', (), {'tool_name': 'add', 'id': self.root, 'arguments': (('a', '1'),)})()
        body = main.restore_tool_state(ctx, activity, None, (), None)
        with self.assertRaises(RestoredBodyError) as caught:
            await body()
        self.assertIn('automatic retry is unsafe', str(caught.exception))
        self.assertIn("ref", str(caught.exception))
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((TextChunk('args'),), author=self.root))
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((TextChunk('out'),), author=self.root))
        self.assertIsNone(await main.restore_tool_state(ctx, activity, None, (), None)(), 'выход в ленте — void')
        self.assertIn('mcp_tools.restore_anomaly_output_present', [n.code for n in self.notifications(self.kernel)])
        self.assertIsNone(main.get_tool_i_state(ctx, None, activity))
        self.assertIsNone(main.get_tool_p_state(ctx, None, activity, None, []))

class StubbornServerTest(McpStandCase):
    """Сервер, не выходящий по концу входа, снимается деревом после вежливой паузы."""
    OVERRIDES = {('stdio', 'kill_grace_sec'): 1}
    SERVERS = {'ref': server_entry('--ignore-stdin-end')}

    async def test_stubborn_server_is_killed(self):
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        pid = manager.record('ref').connection.transport.pid
        await self.kernel.kernel_shutdown_async(0)
        self.assertTrue(await self.wait_for(lambda: not _alive(pid), STAND_DEADLINE))


class StartFailuresTest(McpStandCase):
    WAIT_FOR = ('echo',)
    SERVERS = {
        'ref': server_entry(),
        'dead': server_entry('--die-on-start'),
        'refusing': server_entry('--fail-init'),
        'ancient': server_entry('--version', '2023-01-01'),
        'remote': {'url': 'https://example.invalid/mcp'},
        'off': server_entry(disabled=True),
    }

    async def test_failed_servers_register_nothing_and_say_why(self):
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        ok = await self.wait_for(lambda: all(manager.record(name).state == 'failed'
                                             for name in ('dead', 'refusing', 'ancient', 'remote')))
        self.assertTrue(ok, {name: manager.record(name).state for name in self.SERVERS})
        self.assertIn('fatal: cannot start', manager.record('dead').failure, 'хвост stderr в причине')
        self.assertIn('init refused', manager.record('refusing').failure)
        self.assertIn('2023-01-01', manager.record('ancient').failure)
        self.assertEqual(manager.record('off').state, 'down', 'выключенный в конфиге не поднимается')
        failed = [n for n in self.notifications(self.kernel) if n.code == 'mcp_tools.server_start_failed']
        self.assertEqual(len(failed), 4)
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('mcp_echo'), 'аватары только от живого')


class NoLiftTest(McpStandCase):
    """Политика подъёма `never` (вопрос В1): упавший сервер не поднимается — вызов получает отказ «поднять модуль не
    может», процесс новый не запускается."""
    OVERRIDES = {('configs', 'lift_default'): 'never'}

    async def test_fallen_server_stays_down(self):
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        finished, _, _ = await self.call('crash')
        self.assertEqual(finished.outcome, 'error')
        again, _, _ = await self.call('echo', text='again')
        self.assertEqual((again.outcome, again.error_code), ('error', 'mcp_tools.server_unavailable'))
        self.assertIn('cannot be started by the module', again.error_text)
        self.assertFalse(manager.record('ref').connection.alive())


class BrowserActTest(McpStandCase):
    """Акт `mcp_tools.browser.open` (вопрос В8): зарегистрирован модулем; на Linux без рабочего стола браузер не
    открывается (иначе `webbrowser` занял бы терминал текстовым браузером) — честное `False`."""
    WAIT_FOR = ()

    async def test_headless_linux_does_not_open(self):
        import contextlib
        import sys
        from tests._support import world
        if not sys.platform.startswith('linux'):
            self.skipTest('проверка безголового Linux')
        act = self.kernel.acts.kernel_get_act_atomic('mcp_tools.browser.open')
        with contextlib.ExitStack() as stack:
            stack.enter_context(world.env_override('DISPLAY', None))
            stack.enter_context(world.env_override('WAYLAND_DISPLAY', None))
            self.assertIs(act.run('http://127.0.0.1:1/never').value, False)
