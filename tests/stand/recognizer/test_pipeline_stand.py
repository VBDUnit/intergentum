# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Синхронный пайплайн (ТЗ 2.3 §2.7–§2.11, арх модуля §5): ответ под вызовом той же операцией — слот запуска или
заполненный отказ; n вызовов — n ответов подряд; права — отказ без подмены; исход на плоскости; зоны; вложения;
вето вставки ответа — откат запуска; чужой автор — без ответов; потуга — отказ с просьбой переписать."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.events import FORM_SYNC, HandlerResult
from tests.stand.recognizer._support import GLOBAL, RecognizerStandCase, TESTER, A, as_module

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'


def call(name, args='{"path": "a.txt"}'):
    return CALL.format(name=name, args=args)


class PipelineCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'
        self.register_tool('read_file', body, aliases=('cat',))
        self.register_tool('delete_file', body)
        self.register_tool('delete_files', body, arguments=(A('paths'),))
        self.register_tool('show', body, arguments=(A('files', 'chunks'),))
        self.agent_id = self.agent()

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    def children(self):
        return self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()


class ExecuteTest(PipelineCase):
    def test_exact_call_gets_a_slot_right_under_it(self):
        self.right(self.agent_id, 'read_file')
        call_id = self.say(self.agent_id, call('read_file'))
        feed = self.feed(self.agent_id)
        position = [m.id for m in feed].index(call_id)
        slot = feed[position + 1]
        meta = self.meta_of(slot)
        self.assertEqual(slot.chunks, ())
        self.assertEqual((meta['answer'], meta['recognizer.tool'], meta['recognizer.call_index']),
                         (True, 'read_file', 0))
        self.assertEqual(meta['inference.author_override'], 'tool')
        self.assertEqual(meta['compress.disable'], 1)
        self.assertEqual(meta['recognizer.args'], 'path=a.txt')
        self.assertEqual(len(self.children()), 1)
        self.assertEqual(slot.author, self.children()[0])
        self.assertTrue(self.meta_of(feed[position])['recognizer.scanned'])

    def test_two_calls_two_answers_in_order(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('read_file') + '\n' + call('read_file', '{"path": "b.txt"}'))
        self.assertEqual([self.meta_of(m)['recognizer.call_index'] for m in self.answers()], [0, 1])
        self.assertEqual([self.meta_of(m)['recognizer.args'] for m in self.answers()], ['path=a.txt', 'path=b.txt'])

    def test_typo_runs_the_accessible_tool(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('raed_file'))
        self.assertEqual(self.meta_of(self.answers()[0])['recognizer.tool'], 'read_file')
        self.assertEqual(len(self.children()), 1)

    def test_structural_value_becomes_text(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('read_file', '{"path": ["a", 1]}'))
        self.assertEqual(self.meta_of(self.answers()[0])['recognizer.args'], 'path=["a", 1]')


class EmptyBlockTest(PipelineCase):
    """Письмо сессии графов 03.11: печать ядра с пустым строковым аргументом (`ключ: |-` и пустая строка) перед другим
    аргументом — тело тула получает все аргументы, следующий за пустым не теряется."""

    async def test_an_empty_argument_does_not_eat_the_next_one(self):
        got = []

        async def body(**kwargs):
            got.append(kwargs)
            return 'done'
        self.register_tool('run_process', body, arguments=(A('path'), A('arguments', optional=True),
                                                           A('stdin', optional=True)))
        self.right(self.agent_id, 'run_process')
        with as_module(TESTER):
            text = self.kernel.kernel_generate_tool_call_text_atomic('run_process', (('path', 'wc'), ('arguments', ''),
                                                                                     ('stdin', 'y')))
        self.assertIn('arguments: |-\n\nstdin: y', text, 'печать ядра — та, о которой письмо')
        self.say(self.agent_id, text)
        self.assertEqual(len(self.children()), 1, 'вызов исполнен, не отказ')
        self.assertTrue(await self.wait_for(lambda: bool(got), 5))
        self.assertEqual(got[0].get('stdin'), 'y')
        self.assertEqual(got[0].get('arguments'), '')


class RefuseTest(PipelineCase):
    def refusal(self):
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        meta = self.meta_of(answers[0])
        self.assertTrue(meta['recognizer.refused'])
        self.assertEqual(answers[0].author, self.agent_id)
        self.assertEqual(self.children(), ())
        return self.text_of(answers[0])

    def test_no_right_is_refused_not_substituted(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('delete_file'))
        self.assertIn('delete_file', self.refusal())
        self.assertTrue(self.notifications(self.kernel, code='recognizer.call_refused', severity='INFO'))

    def test_unknown_tool_without_candidates(self):
        self.say(self.agent_id, call('zzz_frobnicate'))
        self.assertIn('zzz_frobnicate', self.refusal())

    def test_missing_attachment(self):
        self.right(self.agent_id, 'show')
        self.say(self.agent_id, call('show', '{"files": "нет-такого.png"}'))
        self.assertIn('нет-такого.png', self.refusal())


class AttachmentTest(PipelineCase):
    def test_legacy_full_id_is_shown_as_a_canonical_reference(self):
        self.right(self.agent_id, 'show')
        message = Message((TextChunk('содержимое', extension='txt'),), author=self.root)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, message)
        chunk = message.chunks_non_atomic()[0]
        self.say(self.agent_id, call('show', '{"files": "%s"}' % chunk.visible_name))
        self.assertEqual(len(self.children()), 1)
        self.assertEqual(self.meta_of(self.answers()[0])['recognizer.args'], f'files={chunk.attachment_reference}')

    def attach(self, *texts):
        message = Message(tuple(TextChunk(text, extension='txt') for text in texts), author=self.root)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, message)
        return [chunk.attachment_reference for chunk in message.chunks_non_atomic()]

    def refusal(self):
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        self.assertTrue(self.meta_of(answers[0])['recognizer.refused'])
        self.assertEqual(self.children(), ())
        return self.text_of(answers[0])

    def test_list_of_names_is_one_name_per_line(self):
        """Список, разобранный колеёй (вольный JSON), — как имена по одному на строку."""
        self.right(self.agent_id, 'show')
        first, second = self.attach('один', 'два')
        self.say(self.agent_id, call('show', '{"files": ["%s", "%s"]}' % (first, second)))
        self.assertEqual(len(self.children()), 1)
        self.assertFalse(self.meta_of(self.answers()[0]).get('recognizer.refused'))

    def test_json_array_text_is_a_list(self):
        """Массив нативного вызова провайдера доходит текстом `["a", "b"]` (кавычки `"` в имени чанка невозможны)."""
        self.right(self.agent_id, 'show')
        first, second = self.attach('один', 'два')
        self.say(self.agent_id, call('show', '{"files": "[\\"%s\\", \\"%s\\"]"}' % (first, second)))
        self.assertEqual(len(self.children()), 1)
        self.assertFalse(self.meta_of(self.answers()[0]).get('recognizer.refused'))

    def test_delimited_attachment_scalar_from_the_json_dialect(self):
        self.right(self.agent_id, 'show')
        first, second = self.attach('один', 'два')
        self.say(self.agent_id, call('show', '{"files": "%s, %s"}' % (first, second)))
        self.assertEqual(len(self.children()), 1)
        self.assertEqual(self.meta_of(self.answers()[0])['recognizer.args'], f'files={first}\n{second}')

    def test_native_array_through_the_call_printer(self):
        """Нативный вызов провайдера: инференс печатает массив текстом (`argument_text`) генератором ядра, распознаватель
        разбирает напечатанное — список вложений доходит целым."""
        self.right(self.agent_id, 'show')
        first, second = self.attach('один', 'два')
        with as_module(TESTER):
            text = self.kernel.kernel_generate_tool_call_text_atomic(
                'show', (('files', '["%s", "%s"]' % (first, second)),))
        self.say(self.agent_id, text)
        self.assertEqual(len(self.children()), 1)
        self.assertEqual(self.meta_of(self.answers()[0])['recognizer.args'], f'files={first}\n{second}')

    def test_file_path_is_refused_as_a_file(self):
        """Путь файловой системы — не вложение: отказ с советом прочитать файл тулом (044 v26.53-dq)."""
        for path in ('/home/u/a.pdf', './a.pdf', 'docs/a.pdf', 'C:\\\\x\\\\a.pdf'):
            with self.subTest(path=path):
                self.agent_id = self.agent()
                self.right(self.agent_id, 'show')
                self.say(self.agent_id, call('show', '{"files": "%s"}' % path))
                text = self.refusal()
                self.assertIn('full ID', text)
                self.assertIn('ask the task author', text)
                self.assertNotIn('read_binary_file', text)

    def test_broken_list_is_refused_as_a_list(self):
        for value in ('"[\\"a.txt\\", "', '["a.txt", 1]', '[["a.txt"]]'):
            with self.subTest(value=value):
                self.agent_id = self.agent()
                self.right(self.agent_id, 'show')
                self.say(self.agent_id, call('show', '{"files": %s}' % value))
                self.assertIn('list of attachments', self.refusal())


class GateTest(PipelineCase):
    def test_foreign_author_gets_nothing(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('read_file'), author=self.root)
        self.assertEqual(self.answers(), [])
        self.assertEqual(self.children(), ())

    def test_vetoed_answer_rolls_the_launch_back(self):
        self.right(self.agent_id, 'read_file')

        def veto(payload):
            message = getattr(payload, 'message', None)
            if message is not None and message.meta.find_visible('answer')[1] is True and not message.chunks_non_atomic():
                return HandlerResult.veto('проверка вето слота')
            return None
        with as_module(TESTER):
            self.kernel.events.kernel_subscribe_atomic('before_kernel_insert_message_after_atomic', veto, FORM_SYNC)
        self.say(self.agent_id, call('read_file'))
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        self.assertTrue(self.meta_of(answers[0])['recognizer.refused'])
        self.assertEqual(self.children(), (), 'активность запуска удалена')
