# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.14 и записка `design_bootstrap_and_run.md` §3, §5: захват канала в `init`; корень из настроек (тул /
агент) и из `launch_params`; наружу — только сообщения, написанные корневой (запись вызова тула — тоже, пока её не
затенили `override_stdio_integration`); фильтр эха; конец входа — по настройкам `[eof]` (агент кончается, тул
отменяется, не послушался — снос по таймауту; без отмены — комната живёт); у дочернего процесса конец входа — всегда
отмена и снос по таймауту; `finish` — снос; Run кончается вместе с главной комнатой; неудача создания корневой —
CRITICAL и ненулевой код; таймаут ожидания `launch_params` и закрытие канала до него — ERROR и ненулевой код. Настоящие
процессы `python -m launch.main`."""
import os
import signal
import unittest

from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.tools.model import OUTCOME_VOID
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase

#: Таймаут отмены корня в стенде: упрямец не слушает отмену, процесс обязан выйти через столько секунд сносом комнаты.
CANCEL_TIMEOUT = 1
from tests.stand.process_rooms._support import as_module, text, wait_until_async


def _root_tool(name, **args):
    values = {'kind': 'tool', 'name': name}
    if args:
        values['args'] = args
    return {'root': values}


class SettingsRootTest(BootstrapStandCase):
    async def test_tool_root_from_settings_answers_on_stdout_and_exits_zero(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_answer', text='привет'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: False, received)          # до конца потока
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertIn('ответ: привет', received, 'ответ корневой — на stdout строкой текстового протокола')
        # Многострочное сообщение текстовый протокол несёт одной строкой (переводы строк — `\v`, 075).
        self.assertTrue(any('text: привет' in line for line in received),
                        f'запись вызова тула написана корневой — по умолчанию уходит наружу: {received}')

    async def test_an_override_drops_the_call_record_and_delegates_the_rest_to_base(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(extra=('boot_quiet',), **_root_tool('boot_answer', text='тихо'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: False, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertIn('ответ: тихо', received, 'остальное решил затенённый: ответ ушёл')
        self.assertFalse(any('text: тихо' in line for line in received), f'запись вызова вырезало затенение: {received}')

    async def test_an_override_of_both_sides_changes_the_input_and_sends_the_output_twice(self):
        """Затенение обеих сторон публичными функциями модуля: асинхронная доставка кладёт в ленту изменённое
        сообщение (верхний регистр), отправка зовёт затенённую дважды — ответ эха на stdout двумя строками."""
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(extra=('boot_upper',), **_root_tool('boot_echo'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.say(child, 'тише')
        await self.lines_until(child, lambda lines: lines.count('эхо: ТИШЕ') >= 2, received)
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(received.count('эхо: ТИШЕ'), 2, f'вход изменён затенением, ответ ушёл дважды: {received}')
        self.assertNotIn('эхо: тише', received)

    async def test_only_what_the_root_wrote_goes_out(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_foreign'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: 'своё-0905' in lines, received)
        await self.say(child, 'стоп')
        await self.lines_until(child, lambda lines: False, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertNotIn('чужое-1992', received, 'сообщение чужого автора в ленте корневой наружу не уходит')

    async def test_a_batch_into_the_root_feed_is_projected_whole_and_in_order(self):
        """ТЗ 1.15ж, пакет 1.5 (N-02, B-02): пачка сообщений одной операцией в ленту корневой — обе строки на stdout,
        в порядке пачки, до финала."""
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_batch'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: False, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertEqual([line for line in received if line in ('пачка 1', 'пачка 2', 'готово')],
                         ['пачка 1', 'пачка 2', 'готово'])

    async def test_projection_carries_input_and_filters_its_echo(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_echo'))
        child = await self.spawn(kernel, modules, settings, 'первое')
        received = []
        await self.lines_until(child, lambda lines: 'эхо: первое' in lines, received)
        await self.say(child, 'второе')
        await self.lines_until(child, lambda lines: 'эхо: второе' in lines, received)
        await self.say(child, 'стоп')
        await self.lines_until(child, lambda lines: False, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertIn('пока', received, 'финал корневой-тула — последняя строка')
        self.assertNotIn('второе', received, 'вход от stdin обратно не проецируется')
        self.assertNotIn('первое', received, 'стартовое сообщение (хвост argv) — тоже от stdin')

    async def test_end_of_input_cancels_the_tool_root_and_exits_zero(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_echo'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.say(child, 'есть кто')
        await self.lines_until(child, lambda lines: 'эхо: есть кто' in lines, received)
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)

    async def test_a_tool_root_deaf_to_cancel_is_demolished_after_the_timeout(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(eof={'cancel_timeout': CANCEL_TIMEOUT}, **_root_tool('boot_stubborn'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.say(child, 'слышишь')
        await self.lines_until(child, lambda lines: 'эхо: слышишь' in lines, received)
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, f'снос комнаты по таймауту отмены — штатный конец Run: {stderr}')

    async def test_without_cancel_on_end_of_input_the_tool_root_lives_on(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(eof={'cancel_tool': False}, **_root_tool('boot_echo'))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.say(child, 'держись')
        await self.lines_until(child, lambda lines: 'эхо: держись' in lines, received)
        await child.channel().close_write_async()
        self.assertIsNone(await child.wait_async(1.0), 'вход иссяк, отмена выключена — корневая живёт')
        await child.kill_async(tree=True)

    async def test_agent_root_from_settings_gets_its_task_and_ends_with_the_input(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(root={'kind': 'agent', 'task': 'сложить два и два'})
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: 'сложить два и два' in lines, received)
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertNotIn('bootstrap.root_create_failed', stderr, 'без модуля ролей — голый агент, не отказ')

    async def test_a_streamed_answer_of_the_agent_root_goes_to_a_text_peer_once_and_whole(self):
        """Решение владельца 05.11: ответ модели рождается пустой вставкой и дописывается правками — текстовому
        собеседнику (второго уровня у него нет) он уходит одной строкой целиком по переходу `inference.token_receiving`
        true→false (М-5, реестр 120); пустой строки при рождении ответа нет."""
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(extra=('boot_stream',), root={'kind': 'agent', 'task': 'жди'})
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: 'жди' in lines, received)
        await self.say(child, 'два')
        await self.lines_until(child, lambda lines: 'ответ: ДВА' in lines, received)
        await child.channel().close_write_async()
        await self.lines_until(child, lambda lines: False, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(received.count('ответ: ДВА'), 1, received)
        self.assertNotIn('', received, 'рождение пустого ответа наружу не уходит')
        self.assertNotIn('ответ: ', received, 'недописанный ответ наружу не уходит')

    async def test_agent_root_is_born_with_its_role_set_before_the_task(self):
        """ТЗ 2.5 §5: набор роли собирается до рождения корня (`roles_build(роль, {task})`) и ложится стартовыми
        сообщениями одной операцией создания комнаты — агент просыпается сразу со всем; проза — раньше задачи."""
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(extra=('boot_roles',),
                                            root={'kind': 'agent', 'role': 'coding', 'task': 'сложить два и два'})
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: 'сложить два и два' in lines, received)
        self.assertIn('ROLE coding FOR сложить два и два', received)
        self.assertLess(received.index('ROLE coding FOR сложить два и два'), received.index('сложить два и два'))
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertEqual(code, 0, stderr)
        self.assertNotIn('bootstrap.role_unavailable', stderr)

    async def test_agent_root_with_a_role_that_does_not_build_is_critical(self):
        """Роль названа, а не собирается — корневую по настройкам поднять нельзя: CRITICAL и ненулевой код."""
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(extra=('boot_roles',),
                                            root={'kind': 'agent', 'role': 'missing', 'task': 'сложить два и два'})
        child = await self.spawn(kernel, modules, settings)
        code, stderr = await self.finish(child)
        self.assertNotEqual(code, 0)
        self.assertIn('bootstrap.root_create_failed', stderr)

    async def test_root_that_cannot_be_created_is_critical_and_a_nonzero_exit(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('no_such_tool'))
        child = await self.spawn(kernel, modules, settings)
        code, stderr = await self.finish(child)
        self.assertNotEqual(code, 0)
        self.assertIn('bootstrap.root_create_failed', stderr)


class ChannelRootTest(BootstrapStandCase):
    async def test_launch_params_timeout_is_an_error_and_a_nonzero_exit(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(channel={'launch_params_timeout_sec': 1})
        child = await self.spawn(kernel, modules, settings, '--stdio_protocol=native', '--root_room=channel')
        code, stderr = await self.finish(child)
        self.assertNotEqual(code, 0)
        self.assertIn('bootstrap.launch_params_timeout', stderr)

    async def test_channel_closed_before_launch_params_is_an_error_and_a_nonzero_exit(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set()
        child = await self.spawn(kernel, modules, settings, '--stdio_protocol=native', '--root_room=channel')
        await child.channel().close_write_async()
        code, stderr = await self.finish(child)
        self.assertNotEqual(code, 0)
        self.assertIn('bootstrap.channel_closed', stderr)
        self.assertNotIn('bootstrap.launch_params_timeout', stderr, 'закрытие канала — не таймаут')

    async def test_process_room_on_the_real_bootstrap_answers_and_ends_like_any_tool(self):
        kernel = await self.parent_kernel()
        outcomes = self.finished(kernel)
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('boot_answer', (('text', 'вопрос'),)), 'process')
        log = logs[room_id]
        await self.gone(kernel, room_id)
        self.assertIn('ответ: вопрос', log)
        self.assertEqual(outcomes[room_id][0], OUTCOME_VOID)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_neighbour_message_reaches_the_child_as_stdin_and_does_not_come_back(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.channel_of(room_id) is not None, CHILD_DEADLINE))
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('привет, ребёнок'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: привет, ребёнок' in log, CHILD_DEADLINE),
                        'у ребёнка сообщение соседа — от stdin: корень-эхо его увидел')
        feed = [message.chunks_non_atomic()[0].text
                for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertEqual(feed.count('привет, ребёнок'), 1, 'своё сообщение не вернулось эхом')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_edits_go_both_ways_as_the_second_level(self):
        """ТЗ 1.15и, пакет А: правка и удаление сообщений корня у ребёнка доезжают до зеркала у родителя; правка
        родителем своего сообщения доезжает до ребёнка (он видит исправленный вход); эха нет ни в одну сторону."""
        kernel = await self.parent_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_edits'), 'process')

        def texts():
            if not kernel.activities.kernel_activity_exists_atomic(room_id):
                return []
            return [message.chunks_non_atomic()[0].text
                    for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertTrue(await wait_until_async(lambda: CLEAN in texts(), CHILD_DEADLINE), texts())
        self.assertNotIn(DRAFT, texts(), 'правка черновика у ребёнка заменила его в зеркале, а не легла рядом')
        self.assertTrue(await wait_until_async(lambda: TEMPORARY not in texts(), CHILD_DEADLINE),
                        'удаление у ребёнка доехало до зеркала')
        mine = text('исходное')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, mine)
        self.assertTrue(await wait_until_async(lambda: 'эхо: исходное' in texts(), CHILD_DEADLINE))
        with as_module('neighbour'):
            kernel.activities.kernel_replace_or_add_message_atomic(room_id, mine.id, text('исправлено'))
            kernel.activities.kernel_add_message_atomic(room_id, text(SHOW))
        self.assertTrue(await wait_until_async(lambda: any(t.startswith(SHOWN) for t in texts()), CHILD_DEADLINE))
        shown = next(t for t in texts() if t.startswith(SHOWN))
        self.assertEqual(shown, SHOWN + 'исправлено|' + SHOW, 'правка родителя доехала до ребёнка до «покажи»')
        self.assertEqual(texts().count('исправлено'), 1, 'правка не вернулась эхом')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_delete_from_outside_sends_finish_and_the_child_exits(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self.wait_shell_attached(kernel, room_id)
        # «Подключено» — канал открыт, но заказ корневой ещё может быть в пути (снос раньше заказа — другой сценарий,
        # ребёнок выходит с 0, не дойдя до корневой). Эхо пробы доказывает: корневая поднята и читает вход.
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('проба-905'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: проба-905' in logs[room_id], CHILD_DEADLINE),
                        'корневая ребёнка поднята и слушает вход')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE))
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'finish — штатный выход, не убийство по дедлайну')

    async def test_orphan_on_the_real_bootstrap_destroys_itself(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(
                None, AgentActivityParams(start_messages=(text(RAISED_MARK),)), 'process')
        await self.wait_shell_attached(kernel, room_id)
        # Закрытие записи раньше заказа корневой — другой исход (канал закрылся до `launch_params`, код не ноль). Стартовое
        # сообщение корневой ребёнок проецирует наверх, как только она создана: его возврат — признак «корневая поднята».
        self.assertTrue(await wait_until_async(lambda: RAISED_MARK in logs[room_id], CHILD_DEADLINE),
                        'корневая ребёнка поднята и проецирует ленту')
        kernel.rooms.channel_of(room_id).close_write()
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'сирота вышел сам, штатно')


#: Тексты корня-правщика стенда (фикстура `boot_tools`, импортируема только у ребёнка — дубль значений).
DRAFT, CLEAN, TEMPORARY, SHOW, SHOWN = 'черновик-1992', 'чистовик-0905', 'временное-905', 'покажи', 'видно: '
#: Стартовое сообщение агентной корневой: ребёнок проецирует его наверх сразу после создания корневой.
RAISED_MARK = 'корневая поднята-905'
#: Залп сообщений корня перед сигналом остановки: очередь вывода проекции заведомо не пуста, когда приходит сигнал.
FLOOD = 509
#: Прощание фикстуры `boot_tools` на её стадии подготовки к выгрузке (её `tools.FAREWELL`; фикстура импортируема
#: только у ребёнка): корень-тул умирает вместе с тулом при остановке сущностей модуля — прощаться можно только до неё.
FAREWELL = 'прощай'


class StopSignalTest(BootstrapStandCase):
    """ТЗ 1.15ж, пакет 1.18 (B-04): сигнал ОС — источник остановки (070 §6); хвост очереди вывода и финальные сообщения
    умирающих модулей уходят в stdout до выгрузки bootstrap (стадия подготовки к выгрузке, арх 060)."""

    @unittest.skipUnless(os.name == 'posix', 'сигнал процессу — POSIX')
    async def test_sigterm_with_a_full_output_queue_writes_everything_and_the_farewell_of_a_dying_module(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.module_set(**_root_tool('boot_flood', count=str(FLOOD)))
        child = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(child, lambda lines: 'залп 1' in lines, received)
        os.kill(child.pid, signal.SIGTERM)
        await self.lines_until(child, lambda lines: FAREWELL in lines, received)
        code, stderr = await self.finish(child)
        self.assertEqual(code, 128 + signal.SIGTERM, stderr)
        self.assertEqual([line for line in received if line.startswith('залп ')],
                         [f'залп {index}' for index in range(1, FLOOD + 1)], 'очередь вывода дописана целиком')
        self.assertIn(FAREWELL, received, f'прощание умирающего модуля ушло наружу: писатель жил до выгрузки bootstrap; stderr: {stderr}')
        self.assertGreater(received.index(FAREWELL), received.index(f'залп {FLOOD}'))
