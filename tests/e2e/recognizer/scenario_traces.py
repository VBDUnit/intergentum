# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонные трассы концепта 110 на дамми-инференсе (ТЗ 2.3 §7 «Golden-трассы 110»): одно настоящее ядро и четыре
настоящих модуля — инференс (дамми-провайдер по сценарию), распознаватель, пересылка, базовые тулы. Никто из них не
знает сценария целиком: модель пишет вызов текстом, распознаватель ставит ответ под вызовом и запускает тул, пересылка
кладёт результат в слот, инференс продолжает генерацию после заполнения. Трассы — данными в
`tests/golden/traces_110/traces.toml`; здесь — тулы трасс, разметка ленты метками и инварианты.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_traces_e2e.py` — копия пакета
модуля в процессе тестов одна (правило «один модуль — одна папка на процесс»), и быстрые стенды её уже заняли.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import unittest

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.message import Message
from tests._support.module_packages import load_modules
from tests._support import world
from tests.base import ROOT
from tests.stand.inference import _support as inference_stand
from tests.stand.inference._support import A, InferenceStandCase, as_module

TRACES = os.path.join(ROOT, 'tests', 'golden', 'traces_110', 'traces.toml')
#: Модули трасс — каждый из своей поставки, в одной папке набора (копия инференса — та, что правит стенд).
COMPANIONS = ('recognizer', 'forwarding', 'basic_tools')
TABLE = {name: {'critical': True} for name in ('inference',) + COMPANIONS}
#: Аргументы тулов трасс: у права каждого — ограничение const.true (нет ограничения — нельзя ничего).
TOOL_ARGUMENTS = {'echo': ('text',), 'hold': (), 'nest': (), 'secret_op': (), 'finish_task': ('answer',),
                  'run_in_background': (), 'long_wait': ()}
TRACE_SECONDS = 15.0
_COPIED = []


def _traces(path=TRACES):
    return {trace['name']: trace for trace in world.read_toml(path)['trace']}


def _module_set():
    """Папка набора стенда инференса и рядом — копии остальных модулей трасс (один раз на процесс)."""
    folder = inference_stand.module_set()
    if not _COPIED:
        for name in COMPANIONS:
            world.copy_tree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=world.ignore_patterns('__pycache__', 'tests'))
        _COPIED.append(folder)
    return folder


def right_text(tool, deny=False):
    arguments = TOOL_ARGUMENTS[tool]
    constraints = ('arguments:\n' + ''.join(f'  {name}:\n    constraint: |\n      assert: const.true\n'
                                            for name in arguments)) if arguments else ''
    return f'tool: {tool}\n' + ('deny: true\n' if deny else '') + constraints


class TracesCase(InferenceStandCase):
    #: Файл эталонов трасс класса (трассы ролей — свой файл, `scenario_role_traces.py`).
    TRACES_FILE = TRACES
    #: Коды оповещений, которые трассы класса допускают в ассерте тишины (по умолчанию — никаких).
    ALLOWED_LOUD = ()

    async def asyncSetUp(self):
        self.trace = _traces(self.TRACES_FILE)[self._testMethodName[len('test_'):]]
        self.SCRIPT = tuple(tuple(step) for step in self.trace['script'])
        self.gate = []
        await super().asyncSetUp()
        self.register_tool('echo', self._echo, arguments=(A('text'),))
        self.register_tool('hold', self._hold)
        self.register_tool('nest', self._nest)
        self.register_tool('secret_op')
        self.register_tool('long_wait', self._long_wait, meta=(('interrupt_on_newer_message', True),))

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    def _forward_stub(self, payload):
        return None                                      # пересылка в трассах настоящая

    # --- тулы трасс ---

    @staticmethod
    async def _echo(text):
        return text

    async def _hold(self):
        while not self.gate:
            await self.wait_for(lambda: self.gate, 0.05)
        return 'ok'

    async def _long_wait(self):
        """Тул, который просит прервать его чужим сообщением под слотом (канон v26.100): ждёт сигнала распознавателя
        `/interrupt` с его меткой в своей ленте."""
        me = self.kernel.tools.kernel_get_current_activity_atomic().id

        def signalled():
            return [m for m in self.feed(me)
                    if self.meta_of(m).get('recognizer.interrupt') is True and self.text_of(m) == '/interrupt']
        self.assertTrue(await self.wait_for(signalled, TRACE_SECONDS), 'сигнал прерывания пришёл')
        return 'прервано'

    async def _nest(self):
        """Тул-в-туле (110 §4): право себе — в своей ленте, вызов — своей репликой; результат — заполненный слот."""
        me = self.kernel.tools.kernel_get_current_activity_atomic().id
        self.add_right(me, 'echo')
        self.add(me, 'tool: echo\ntext: вложенный', author=me)

        def filled():
            return [m for m in self.feed(me) if self.meta_of(m).get('answer') is True and m.chunks]
        self.assertTrue(await self.wait_for(filled, TRACE_SECONDS), 'вложенный слот заполнен')
        return self.text_of(filled()[0])

    # --- лента ---

    def add_right(self, activity_id, tool, deny=False):
        return self.add(activity_id, right_text(tool, deny), author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))

    def start(self):
        """Агент со стартовыми сообщениями: права, запреты, задача — генерация стартует один раз, при рождении."""
        messages = []
        for tool in self.trace.get('rights', ()):
            messages.append(self._right_message(tool, False))
        for tool in self.trace.get('deny', ()):
            messages.append(self._right_message(tool, True))
        messages.append(Message((TextChunk(self.trace['task']),), author=self.root))
        return self.agent(start_messages=tuple(messages))

    def _right_message(self, tool, deny):
        message = Message((TextChunk(right_text(tool, deny)),), author=self.root)
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'type', 'tool')
        return message

    def marks(self, agent):
        """Лента агента метками эталона."""
        out = []
        for message in self.feed(agent):
            meta = self.meta_of(message)
            text = self.text_of(message)
            if meta.get('escalated_from_chain'):                 # цепочка мёртвых — значение
                out.append(f'escalated:{text}')
            elif meta.get('type') == 'tool':
                out.append('deny' if 'deny: true' in text else 'weak' if meta.get('extended_tool') else 'right')
            elif meta.get('type') == 'system':
                out.append('system')
            elif meta.get('answer') is True:
                tool = meta.get('recognizer.tool')
                out.append(f'refused:{tool}' if meta.get('recognizer.refused') else f'answer:{tool}:{text}')
            elif message.author == agent:
                out.append(f'call:{text[len("tool: "):].split(chr(10))[0]}' if text.startswith('tool: ')
                           else f'text:{text}')
            elif text == self.trace['task']:
                out.append('task')
            else:
                out.append(f'queued:{text}')
        return out

    async def run_to_end(self, agent, **values):
        """Генераций — по числу ходов сценария; лента — как в эталоне (`values` — подстановки `{имя}` эталона)."""
        await self.settle(agent, answers=len(self.trace['script']), seconds=TRACE_SECONDS)
        expected = [mark.format(**values) for mark in self.trace['feed']]
        self.assertTrue(await self.wait_for(lambda: self.marks(agent) == expected, TRACE_SECONDS),
                        f'{self.marks(agent)} ≠ {expected}')
        self.assertEqual(len(self.requests), len(self.trace['script']), 'ровно одна генерация на ход')
        self.assert_no_warnings(self.kernel, self.ALLOWED_LOUD)


class Traces110Test(TracesCase):
    async def test_slot_and_call(self):
        await self.run_to_end(self.start())

    async def test_queue_after_slot(self):
        agent = self.start()
        await self.settle(agent, answers=1, seconds=TRACE_SECONDS)
        self.assertTrue(await self.wait_for(lambda: 'answer:hold:' in self.marks(agent), TRACE_SECONDS), 'слот стоит')
        self.add(agent, self.trace['queued'], author=self.root)
        self.assertEqual(self.marks(agent)[-1], f'queued:{self.trace["queued"]}', 'чужое сообщение — после слота')
        self.assertEqual(len(self.requests), 1, 'при незаполненном слоте генерации нет')
        self.gate.append(True)
        await self.run_to_end(agent)
        self.assertIn(self.trace['queued'], repr(self.request(1)), 'накопленное вошло в контекст одним махом')

    async def test_interrupt_on_newer_message(self):
        """Агент ждёт; ему пишут — ожидание прервано: результат в слоте, новое под ним, генерация видит оба."""
        agent = self.start()
        self.assertTrue(await self.wait_for(lambda: 'answer:long_wait:' in self.marks(agent), TRACE_SECONDS), 'слот стоит')
        self.add(agent, self.trace['queued'], author=self.root)
        await self.run_to_end(agent)
        self.assertIn(self.trace['queued'], repr(self.request(1)), 'новое сообщение вошло в контекст')

    async def test_tool_in_tool(self):
        await self.run_to_end(self.start())

    async def test_no_right_is_refused(self):
        await self.run_to_end(self.start())

    async def test_deny_wins_over_right(self):
        await self.run_to_end(self.start())

    async def test_run_in_background(self):
        agent = self.start()
        await self.settle(agent, answers=2, seconds=TRACE_SECONDS)

        def held():
            return [t for t in self.kernel.tools.kernel_get_running_tools_atomic() if t.tool_name == 'hold']
        self.assertTrue(await self.wait_for(held, TRACE_SECONDS), 'нагрузка запущена')
        child = held()[0].activity_id
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: len(self.children(agent)) == 0, TRACE_SECONDS),
                        'фоновый запуск умер, не дожидаясь нагрузки')
        self.assertTrue(exists(child), 'нагрузка доживает сиротой')
        self.gate.append(True)
        await self.run_to_end(agent, child=child.value)

    async def test_run_in_background_fast_child(self):
        """Нагрузка закончилась раньше `run_in_background`: её результат лежит в помеченном слоте ленты
        `run_in_background` и доезжает агенту в составе ответа «запущено», под заголовком группы; эскалации нет."""
        from kernel.entities.activity import ToolActivity
        slot_texts = []

        def kill_payload(payload):
            """Ворота: тело `run_in_background` ставит метку на слот — значит, ребёнка уже проверило и вот-вот
            завершится; ребёнок «успевает» ровно сейчас (снос внутри той же операции)."""
            if payload.message is None or not payload.message.meta.find_visible('forward_group')[0]:
                return None
            for activity_id in self.acts.kernel_get_descendants_atomic(payload.activity_id):
                activity = self.acts.kernel_find_activity_atomic(activity_id)
                if isinstance(activity, ToolActivity) and activity.tool_name == 'echo':
                    with as_module('tester'):
                        self.acts.kernel_delete_activity_atomic(activity_id)
            return None

        def keep_slot(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if isinstance(activity, ToolActivity) and activity.tool_name == 'run_in_background':
                slot_texts.extend(self.text_of(m) for m in activity.feed.snapshot_non_atomic().messages
                                  if self.meta_of(m).get('forward_group') and m.chunks)
            return None
        self.subscribe(self.kernel, 'after_kernel_change_message_meta_atomic', kill_payload, module='gate')
        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', keep_slot, module='gate')
        agent = self.start()
        await self.settle(agent, answers=2, seconds=TRACE_SECONDS)
        answers = [self.text_of(m) for m in self.feed(agent) if self.meta_of(m).get('recognizer.tool') == 'run_in_background']
        self.assertEqual(len(slot_texts), 1, 'слот нагрузки заполнен до смерти run_in_background и помечен')
        self.assertIn('background result:', answers[0])
        self.assertTrue(answers[0].endswith(slot_texts[0]), answers[0])
        self.assertFalse([m for m in self.feed(agent) if self.meta_of(m).get('escalated_from_chain')], 'эскалации нет')
        self.assert_no_warnings(self.kernel, self.ALLOWED_LOUD)

    def children(self, agent):
        return self.acts.kernel_find_activity_atomic(agent).children_atomic()

    async def test_finish_task(self):
        agent = self.start()
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(agent), TRACE_SECONDS), 'агент завершён')
        last = self.feed(self.root)[-1]
        self.assertEqual(self.text_of(last), self.trace['root_last'])
        self.assert_no_warnings(self.kernel, self.ALLOWED_LOUD)

    async def test_twelve_calls(self):
        await self.run_to_end(self.start())



class FinishTaskAttachmentsE2ETest(InferenceStandCase):
    """ТЗ «finish_task возвращает вложения» §2 (канон v26.176–177): агент называет файл в ответе, но не прикладывает —
    распознаватель отказывает до запуска тула (`recognizer.text_names_attached`), агент жив; повтор с `attachments` —
    агент завершён, у эмиттера последнее сообщение — текст и тот же чанк. Не golden-трасса: имя чанка задано тестом."""
    ANSWER = 'готово, файл deck.txt'
    SCRIPT = (({'content': f'tool: finish_task\nanswer: {ANSWER}'},),
              ({'content': f'tool: finish_task\nanswer: {ANSWER}\nattachments: deck.txt'},))
    RIGHT = ('tool: finish_task\narguments:\n'
             '  answer:\n    uses:\n      - attachments\n    constraint: |\n      assert: bool.all\n      inners:\n'
             '        - assert: recognizer.text_names_attached\n        - assert: dict.value_asserts\n'
             '          key: value\n          inner:\n            assert: str.length_in_range\n'
             '            min: 1\n            max: 1992\n'
             '  attachments:\n    constraint: |\n      assert: chunk.each_asserts\n      min: 1\n      max: 9\n'
             '      inner:\n        assert: const.true\n')

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    def _forward_stub(self, payload):
        return None                                      # пересылка настоящая

    async def test_named_but_not_attached_then_attached(self):
        from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
        right = Message((TextChunk(self.RIGHT),), author=self.root)
        with as_module('tester'):
            right.meta.set(AREA_GLOBAL, 'type', 'tool')
        deck = TextChunk('слайды', identifier=new_identifier_with_custom_tail(ChunkId, 'deck'))
        self.assertEqual(deck.visible_name, 'deck.txt')
        agent = self.agent(start_messages=(right, Message((deck,), author=self.root),
                                           Message((TextChunk('сделай презентацию'),), author=self.root)))
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(agent), TRACE_SECONDS), 'агент завершён')
        self.assertEqual(len(self.requests), 2, 'первый вызов отказан, агент жил и повторил')
        self.assertIn('attachments', repr(self.request(1)), 'причина отказа дошла до модели')
        last = self.feed(self.root)[-1]
        chunks = last.chunks
        self.assertEqual(chunks[0].text, self.ANSWER)
        self.assertEqual([chunk.text for chunk in chunks[1:]], ['слайды'], 'вложение доехало следом за текстом')


class FinishTaskSourcesE2ETest(InferenceStandCase):
    """Право из стоковой роли проходит полный путь от вызова до выдачи постановщику."""
    ANSWER = 'Изучил архив.rar. Презентация готова.'

    async def asyncSetUp(self):
        attachments = 'attachments: deck.pptx\n' if self._testMethodName.endswith('presentation') else ''
        self.SCRIPT = (({'content': f'tool: finish_task\nanswer: {self.ANSWER}\n{attachments}'},),)
        await super().asyncSetUp()

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    def _forward_stub(self, payload):
        return None

    async def finish_with_role(self, role):
        from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
        from kernel.lib import yaml

        text = world.read_text(os.path.join(ROOT, 'modules', 'roles', '.roles', f'{role}.md'))
        header = yaml.load(text.split('\n---\n', 1)[0].removeprefix('---\n'), schema='strict')
        grant = next(right for right in header['tools'] if right['tool'] == 'finish_task')
        right = Message((TextChunk(yaml.dump(grant, schema='strict')),), author=self.root)
        with as_module('tester'):
            right.meta.set(AREA_GLOBAL, 'type', 'tool')
            archive = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'archive', extension='rar', identifier=new_identifier_with_custom_tail(ChunkId, 'архив'))
            deck = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'deck', extension='pptx', identifier=new_identifier_with_custom_tail(ChunkId, 'deck'))
        agent = self.agent(start_messages=(right, Message((archive, deck), author=self.root)))
        exists = self.acts.kernel_activity_exists_atomic
        if not await self.wait_for(lambda: not exists(agent), TRACE_SECONDS):
            self.fail(self.dump(agent))
        self.assertEqual(len(self.requests), 1)
        chunks = self.feed(self.root)[-1].chunks
        self.assertEqual(chunks[0].text, self.ANSWER)
        self.assert_no_warnings(self.kernel)
        return tuple([bytes(await chunk.read_all_async()) for chunk in chunks[1:]])

    async def test_worker_cites_archive_and_delivers_only_presentation(self):
        self.assertEqual(await self.finish_with_role('worker'), (b'deck',))

    async def test_reviewer_cites_source_in_text_only_report(self):
        self.assertEqual(await self.finish_with_role('reviewer'), ())


if __name__ == '__main__':
    unittest.main()
