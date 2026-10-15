# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.1, границы менеджера тулов (080 §2 п.1; обвязка 020): тело тула, проверка перед запуском, функция
настройки корневой комнатного тула — финал как прежде плюс доклад с классом и владельцем тула; сбой обработчика
события финала — общее правило, активность завершается всегда (временная мера `tools.finish_event_failed` снята)."""
from kernel.errors import ErrorKind
from tests.contract.kernel.errors_and_guards._support import ErrorsAsyncContractCase, as_module
from tests.contract.kernel.tools_manager._support import A, TOOL_FINISHED

AGENT_ARGUMENTS = (A('role'), A('task'), A('isolation', optional=True))


async def _falling_body(**kwargs):
    raise ZeroDivisionError('тело тула поделило на ноль')


async def _good_body(**kwargs):
    return 'ok'


def _falling_configure(agent, role, task, isolation=None):
    raise KeyError(f'роли «{role}» нет')


class ToolBoundariesTest(ErrorsAsyncContractCase):
    def kernel_and_root(self, strict):
        kernel = self.make_errors_kernel(strict=strict)
        _room, root = self.room(kernel)
        return kernel, root

    async def test_tool_body_error_keeps_the_error_final_and_is_reported(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel, root = self.kernel_and_root(strict)
                self.register(kernel, 'divider', _falling_body, module='mathy')
                payload = await self.run_tool(kernel, root, 'divider')
                self.assertEqual(payload.outcome, 'error')
                self.assertIn('поделило на ноль', payload.error_text)
                report = self.one_report(ErrorKind.TOOL_BODY_ERROR)
                self.assertEqual(report.culprit, 'mathy')
                self.assertIn('divider', report.where)
                kernel.shutdown()

    async def test_launch_check_error_is_its_own_kind(self):
        """Проверку перед запуском даёт модуль, создающий активность тула (`launch` от имени `tester`), — он и виновник,
        не владелец тула."""
        kernel, root = self.kernel_and_root(strict=True)
        self.register(kernel, 'guarded', _good_body, module='guard_owner')

        async def failing_check():
            raise RuntimeError('снимок прав потерян')
        payload = await self.run_tool(kernel, root, 'guarded', launch_check=failing_check)
        self.assertEqual(payload.outcome, 'error')
        report = self.one_report(ErrorKind.TOOL_LAUNCH_CHECK_ERROR)
        self.assertEqual(report.culprit, 'tester')
        self.assertEqual(report.error_type, 'RuntimeError')

    async def test_room_configure_error_ends_the_room_and_is_reported(self):
        kernel, root = self.kernel_and_root(strict=True)
        self.register_agent_room(kernel, 'broken_room', _falling_configure, AGENT_ARGUMENTS, module='roles')
        finished = self.collect(kernel, TOOL_FINISHED)
        room_id = self.launch(kernel, root, 'broken_room', (('role', 'nobody'), ('task', 't')))
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room_id))
        self.assertEqual([p.outcome for p in finished if p.activity_id == room_id], ['error'])
        report = self.one_report(ErrorKind.ROOM_CONFIGURE_ERROR)
        self.assertEqual(report.culprit, 'roles')
        self.assertEqual(report.error_type, 'KeyError')

    async def test_broken_finish_handler_never_leaves_the_activity_alive(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel, root = self.kernel_and_root(strict)
                self.register(kernel, 'fine', _good_body)

                def falls(payload):
                    raise RuntimeError('обработчик финала упал')
                self.subscribe(kernel, TOOL_FINISHED, falls, module='finish_watch')
                activity_id = self.launch(kernel, root, 'fine')
                await self.wait_gone(kernel, activity_id)
                report = self.one_report(ErrorKind.EVENT_HANDLER_ERROR)
                self.assertEqual(report.culprit, 'finish_watch')
                self.assertEqual(self.notifications(kernel, 'tools.finish_event_failed'), (),
                                 'временная мера 080 §3 снята')
                kernel.shutdown()
