# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонные трассы концепта 110 с модулем ролей (ТЗ 2.5 §7): те же пять модулей, что у трасс распознавателя, и
настоящий модуль ролей. Права агента — из роли: набор `roles_build` ложится стартовыми сообщениями вместе с задачей;
смена роли — `roles_set`; `create_agent` — настоящий тул ролей, ребёнку — свой дамми-провайдер. Эталоны — данными в
`tests/golden/traces_110/roles.toml`; оснастка, метки и инварианты — `scenario_traces.py`.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_role_traces_e2e.py` — копия пакета
модуля в процессе тестов одна, а набор этих трасс шире набора трасс распознавателя.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import unittest

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.message import Message
from tests._support.module_packages import load_modules
from tests._support import world
from tests.base import ROOT
from tests.e2e.recognizer import scenario_traces
from tests.e2e.recognizer.scenario_traces import TRACE_SECONDS, TracesCase
from tests._support.frames import as_activity
from tests.stand.inference._support import A, as_module
from tests.stand.inference.test_provider_stand import provider_section

ROLES = 'roles'
TRACES = os.path.join(ROOT, 'tests', 'golden', 'traces_110', 'roles.toml')
TABLE = dict(scenario_traces.TABLE, **{ROLES: {'critical': True}})
_COPIED = []


def _module_set():
    """Набор трасс распознавателя и рядом — копия модуля ролей (один раз на процесс)."""
    folder = scenario_traces._module_set()
    if not _COPIED:
        world.copy_tree(os.path.join(ROOT, 'modules', ROLES), os.path.join(folder, ROLES),
                        ignore=world.ignore_patterns('__pycache__', 'tests'))
        _COPIED.append(folder)
    return folder


class RoleTracesTest(TracesCase):
    TRACES_FILE = TRACES
    #: Роли эталонов — данные канона, писаны до конвенции ролей 23.10 (вопросы вверх по лестнице): её мягкое
    #: предупреждение здесь законно; саму конвенцию проверяет стенд ролей (`scenario_convention.py`).
    ALLOWED_LOUD = ('roles.convention',)

    async def asyncSetUp(self):
        trace = scenario_traces._traces(TRACES)[self._testMethodName[len('test_'):]]
        if 'kid_script' in trace:
            self.SETTINGS_TAIL = provider_section('kid', base_url='dummy://kid', script=trace['kid_script'])
        shelf = os.path.join(_module_set(), ROLES, '.roles')
        world.makedirs(shelf, exist_ok=True)
        for name in world.listdir(shelf):                         # роли прошлой трассы — прочь: поиск читает диск
            world.remove(os.path.join(shelf, name))
        for name, text in trace.get('roles', {}).items():
            world.write_text(os.path.join(shelf, f'{name}.md'), text)
        await super().asyncSetUp()
        self.register_tool('copy', self._copy, arguments=(A('src'), A('dst')))

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    @staticmethod
    async def _copy(src, dst):
        return dst

    async def call_roles(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(ROLES, function, *args)

    async def start(self):
        """Агент, рождённый с набором роли, слабыми правами и задачей одной операцией; сильные — у корня комнаты."""
        messages = list(await self.call_roles('roles_build', self.trace['role'], {'task': self.trace['task']}))
        for tool in self.trace.get('weak', ()):
            self.add_right(self.root, tool)
            weak = Message((TextChunk(scenario_traces.right_text(tool)),), author=self.root)
            with as_module('tester'):
                weak.meta.set_many(AREA_GLOBAL, [('type', 'tool'), ('extended_tool', True)])
            messages.append(weak)
        messages.append(Message((TextChunk(self.trace['task']),), author=self.root))
        if not self.trace.get('weak'):
            return self.agent(start_messages=tuple(messages))
        # Слабому праву нужно сильное выше по родословной: агент — ребёнок корня (у агента стенда эмиттера нет).
        with as_activity('tester', self.root, self.room_id):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id,
                                                                 AgentActivityParams(start_messages=tuple(messages)))

    async def test_role_set_is_accepted(self):
        """Провал ограничения аргумента — не отказ распознавателя, а заполненный слот с текстом ошибки (110 §2 шаг 3):
        {denied} — этот текст; в нём — имя аргумента и причина."""
        agent = await self.start()
        await self.settle(agent, answers=2, seconds=TRACE_SECONDS)
        copies = [self.text_of(m) for m in self.feed(agent) if self.meta_of(m).get('recognizer.tool') == 'copy']
        self.assertIn('argument «dst» failed', copies[1])
        await self.run_to_end(agent, denied=copies[1])

    async def test_finish_task_by_role(self):
        agent = await self.start()
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(agent), TRACE_SECONDS), 'агент завершён')
        self.assertEqual(self.text_of(self.feed(self.root)[-1]), self.trace['root_last'])
        self.assert_no_warnings(self.kernel, self.ALLOWED_LOUD)

    async def test_role_change(self):
        agent = await self.start()
        await self.settle(agent, answers=2, seconds=TRACE_SECONDS)
        self.assertEqual((await self.call_roles('roles_set', agent, self.trace['switch_to']))[0], self.trace['switch_to'])
        self.assertEqual(len(self.requests), 2, 'смена роли сама агента не будит')
        self.add(agent, self.trace['queued'], author=self.root)
        await self.run_to_end(agent)

    async def test_create_agent(self):
        agent = await self.start()

        def child():
            held = [t for t in self.kernel.tools.kernel_get_running_tools_atomic() if t.tool_name == 'hold']
            return self.acts.kernel_find_activity_atomic(held[0].activity_id).emitter_id if held else None

        def creating():
            return [t for t in self.kernel.tools.kernel_get_running_tools_atomic() if t.tool_name == 'create_agent']
        self.assertTrue(await self.wait_for(child, TRACE_SECONDS), 'ребёнок рождён и ждёт ворот')
        kid = child()
        self.assertTrue(await self.wait_for(lambda: not creating() and 'text:жду' in self.marks(agent),
                                            TRACE_SECONDS), 'create_agent умер, не дожидаясь агента')
        created = [self.text_of(m) for m in self.feed(agent) if self.meta_of(m).get('recognizer.tool') == 'create_agent']
        self.assertTrue(any(created[0] == f'Agent {kid.value} is {verb} with the role worker.'
                            for verb in ('created', 'started')), created)
        self.gate.append(True)
        expected = [mark.format(created=created[0]) for mark in self.trace['feed']]
        self.assertTrue(await self.wait_for(lambda: self.marks(agent) == expected, TRACE_SECONDS),
                        f'{self.marks(agent)} ≠ {expected}')
        self.assertFalse(self.acts.kernel_activity_exists_atomic(kid), 'ребёнок завершён')
        kid_requests = [r for r in self.requests if r[2] == 'dummy://kid']
        self.assertEqual((len(self.requests) - len(kid_requests), len(kid_requests)),
                         (len(self.trace['script']), len(self.trace['kid_script'])), 'ровно одна генерация на ход')
        self.assert_no_warnings(self.kernel, self.ALLOWED_LOUD)


    async def test_create_agent_fast(self):
        """110 §5, краевой случай: субагент закончил, пока тул `create_agent` жив. Ворота — в момент, когда субагент
        получает задачу (сообщение с меткой `roles.task`), ему пишется ответ и он удаляется той же операцией."""
        from kernel.entities.activity import AgentActivity
        from kernel.entities.meta import AREA_SEMILOCAL
        answer = self.trace['fast_answer']

        def finish_at_once(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if not isinstance(activity, AgentActivity) or payload.message is None:
                return None
            if not payload.message.meta.find_visible('roles.task')[0]:
                return None
            with as_module('tester'):
                self.acts.kernel_add_message_atomic(activity.id, Message((TextChunk(answer),), author=activity.id))
                self.acts.kernel_delete_activity_atomic(activity.id)
            return None
        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', finish_at_once, module='gate')
        await self.run_to_end(await self.start())

if __name__ == '__main__':
    unittest.main()
