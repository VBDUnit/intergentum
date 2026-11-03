# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт «модель ↔ система» при вызове тулов (ТЗ `TZ_tool_calls_contract.md` §1–§2, решения владельца 03.11):
вызов либо исполняется целиком, либо не исполняется — и модель узнаёт, что именно произошло.

- §1: вызов колеи `tool: <имя>` (у неё нет явного конца), за которым в том же сегменте остался текст вне аргументов,
  не исполняется; отказ называет, сколько знаков осталось и с чего они начинаются. Правило — свойство колеи, не
  модели: проверяется эталоном печати ядра с любым текстом после, и регрессией — текстами пяти трасс 03.11.
- §2.1: вызов по строке `tool: <известное имя>` не уходит в молчание; упоминание `имя(…)` в прозе — по-прежнему молчит.
- §2.2: отказ и замечание называют факт (незнакомый аргумент — какой и какие есть; обязательного нет — какого);
  образец формата — только после `[remarks].sample_after` ошибок подряд.
- §2.3: закрытое размышление — не кандидат: черновик там не исполняется и не спрашивается.
- §2.5: реплики распознавателя — без автора, с подписью парсера в `inference.from`.
- §2.6: решение по каждому вызову — INFO `recognizer.call_decided`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.recognizer._support import RecognizerStandCase, A

AGENT_X = 'agent_peony_0319460986_vv6_umber_nutmeg'


class ContractCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('send_message', arguments=(A('target_activity_id'), A('text')))
        self.register_tool('finish_task', arguments=(A('answer'),))
        self.register_tool('create_document', arguments=(A('content'), A('format'), A('objects', optional=True),
                                                         A('formulas', optional=True)))
        self.register_tool('read_file')
        self.agent_id = self.agent()
        for tool in ('send_message', 'finish_task', 'create_document', 'read_file'):
            self.right(self.agent_id, tool)

    def print_call(self, tool, arguments):
        return self.kernel.kernel_generate_tool_call_text_atomic(tool, tuple(arguments))

    def children(self):
        return self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()

    def launched(self):
        """Запущенные тулы: (имя, аргументы словарём)."""
        out = []
        for child_id in self.children():
            child = self.acts.kernel_find_activity_atomic(child_id)
            out.append((child.tool_name, dict(child.arguments)))
        return out

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    def replies(self, message_id):
        """Всё, что распознаватель положил после сообщения: ответы под вызовом и реплики в конец ленты."""
        feed = self.feed(self.agent_id)
        at = next(i for i, message in enumerate(feed) if message.id == message_id)
        return feed[at + 1:]

    def notes(self, message_id):
        return [m for m in self.replies(message_id) if self.meta_of(m).get('inference.author_override') == 'user']

    def reply_text(self, message_id):
        return '\n'.join(self.text_of(m) for m in self.replies(message_id))

    def decided(self):
        return [entry for entry in self.kernel.notifications.ring_snapshot() if entry.code == 'recognizer.call_decided']


# --- §1: текст после вызова колеи без терминатора ------------------------------------------------------------------

class UnaccountedTextTest(ContractCase):
    VALUE = '# Отчёт\n\nKEY: value\n- пункт один\n- пункт два\n\nКонец.'

    def test_reference_call_alone_runs_with_the_whole_value(self):
        text = self.print_call('send_message', (('target_activity_id', AGENT_X), ('text', self.VALUE)))
        self.say(self.agent_id, text)
        self.assertEqual(self.launched(), [('send_message', {'target_activity_id': AGENT_X, 'text': self.VALUE})])

    def test_preamble_before_the_call_is_fine(self):
        text = 'Отвечаю соседу.\n\n' + self.print_call('send_message', (('target_activity_id', AGENT_X),
                                                                       ('text', self.VALUE)))
        self.say(self.agent_id, text)
        self.assertEqual(len(self.launched()), 1)

    def test_reference_call_with_any_text_after_is_not_run(self):
        for tail in ("I'll wait for the answer.", 'Жду ответа.', 'Итог: всё отправлено.', '1) первое\n2) второе'):
            with self.subTest(tail=tail):
                agent = self.agent()
                self.right(agent, 'send_message')
                text = self.print_call('send_message', (('target_activity_id', AGENT_X), ('text', 'привет'))) + \
                    '\n\n' + tail
                message_id = self.say(agent, text)
                self.assertEqual(self.acts.kernel_find_activity_atomic(agent).children_atomic(), ())
                feed = self.feed(agent)
                at = next(i for i, message in enumerate(feed) if message.id == message_id)
                reply = '\n'.join(self.text_of(m) for m in feed[at + 1:])
                self.assertIn('send_message', reply)
                self.assertIn(str(len(tail)), reply, 'отказ называет, сколько знаков осталось вне аргументов')
                self.assertIn(tail.splitlines()[0][:20], reply, 'и с чего они начинаются')

    def test_two_calls_in_a_row_both_run(self):
        first = self.print_call('read_file', (('path', 'a.txt'),))
        second = self.print_call('read_file', (('path', 'b.txt'),))
        self.say(self.agent_id, first + '\n\n' + second)
        self.assertEqual([args['path'] for _name, args in self.launched()], ['a.txt', 'b.txt'])

    def test_leaked_think_tag_between_calls_is_not_text(self):
        first = self.print_call('read_file', (('path', 'a.txt'),))
        second = self.print_call('read_file', (('path', 'b.txt'),))
        self.say(self.agent_id, first + '\n</think>\n\n' + second)
        self.assertEqual(len(self.launched()), 2)

    # регрессия: тексты трасс 03.11 (структура дословно, содержимое укорочено)

    def test_trace_yukon_letter_with_lost_indent(self):
        text = ('Он просит конкретнее — перешлю с деталями.\n\n'
                'tool: send_message\n'
                f'target_activity_id: {AGENT_X}\n'
                'text: |-\n'
                '  Вот мой полный лог вызовов, по пунктам:\n'
                '\n'
                '1) get_alive_parent_id (без аргументов) → отказ.\n'
                '\n'
                '2) list_descendants (без аргументов) → «живых потомков нет».\n'
                '\n'
                'Штатно: send_message, set/change/remove_reminder.')
        message_id = self.say(self.agent_id, text)
        self.assertEqual(self.launched(), [], 'огрызок письма не доставляется')
        self.assertIn('1) get_alive_parent_id', self.reply_text(message_id))

    def test_trace_bandung_riddle_without_block_scalar(self):
        text = ('tool: send_message\n'
                f'target_activity_id: {AGENT_X}\n'
                'text: Вот загадка, угадывай:\n'
                '\n'
                'У них есть «руки», но нет рук. Они тикают или стрекочут.')
        message_id = self.say(self.agent_id, text)
        self.assertEqual(self.launched(), [])
        self.assertIn('У них есть', self.reply_text(message_id))

    def test_trace_bream_document_with_markdown_heading(self):
        text = ('tool: create_document\n'
                'content: |-\n'
                '# Возможности агента-консьержа\n'
                '\n'
                '## Роль\n'
                '\n'
                'Консьерж — первый агент в диалоге с человеком.\n'
                'format: docx')
        self.say(self.agent_id, text)
        self.assertEqual(self.launched(), [], 'документ без содержимого не создаётся')


# --- §2.1–§2.2: вызов по имени не молчит, отказ называет факт -----------------------------------------------------

class NamedCallTest(ContractCase):
    def test_trace_yukon_finish_task_report_lines(self):
        """yukon, yoke: строки отчёта без отступа прочитаны как два незнакомых аргумента — было молчание."""
        message_id = self.say(self.agent_id, 'tool: finish_task\nanswer: STATUS: done\nRESULT: готов\n'
                                             'EVIDENCE: Ответ дан текстом.')
        self.assertEqual(self.launched(), [])
        notes = self.notes(message_id)
        self.assertEqual(len(notes), 1, 'вызов по имени тула не уходит в молчание')
        text = self.text_of(notes[0])
        for word in ('finish_task', 'RESULT', 'EVIDENCE', 'answer'):
            self.assertIn(word, text, 'замечание называет незнакомые аргументы и те, что есть')

    def test_trace_jungle_finish_task_tail_pairs(self):
        """jungle, lark: правильный блок, а в конце без отступа повтор ASSUMPTIONS и NOT_DONE."""
        message_id = self.say(self.agent_id, 'Документ выглядит хорошо.\n\ntool: finish_task\nanswer: |-\n'
                                             '  STATUS: done\n  RESULT: Создан документ.\n  NOT_DONE:\n'
                                             'ASSUMPTIONS: Имя файла назначено автоматически.\nNOT_DONE:')
        self.assertEqual(self.launched(), [])
        text = '\n'.join(self.text_of(m) for m in self.notes(message_id))
        self.assertIn('ASSUMPTIONS', text)

    def test_trace_bream_unknown_argument_is_a_fact_not_a_question(self):
        message_id = self.say(self.agent_id, 'tool: create_document\ncontent: Текст.\nformat: docx\n'
                                             'file_path: report.docx')
        self.assertEqual(self.launched(), [])
        text = '\n'.join(self.text_of(m) for m in self.notes(message_id))
        self.assertIn('file_path', text)
        for allowed in ('content', 'format', 'objects', 'formulas'):
            self.assertIn(allowed, text, 'перечень аргументов, которые у тула есть')

    def test_missing_required_argument_is_named(self):
        message_id = self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
        self.assertEqual(self.launched(), [])
        self.assertIn('format', '\n'.join(self.text_of(m) for m in self.notes(message_id)))

    def test_mention_in_prose_stays_silent(self):
        message_id = self.say(self.agent_id, 'Позже вызову read_file(path), когда будет путь.')
        self.assertEqual(self.launched(), [])
        self.assertEqual(self.notes(message_id), [], 'упоминание в прозе — не вызов')

    def test_sample_only_after_repeated_errors(self):
        texts = []
        for _ in range(3):
            message_id = self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
            texts.append('\n'.join(self.text_of(m) for m in self.notes(message_id)))
        self.assertNotIn('tool: create_document', texts[0], 'первая ошибка — только факт')
        self.assertIn('tool: create_document', texts[2], 'третья подряд — с образцом печати ядра')

    def test_a_good_call_resets_the_streak(self):
        for _ in range(2):
            self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
        self.say(self.agent_id, self.print_call('read_file', (('path', 'a.txt'),)))
        message_id = self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
        self.assertNotIn('tool: create_document', '\n'.join(self.text_of(m) for m in self.notes(message_id)))


class DeclarationsTest(ContractCase):
    """Право (`type=tool`) и проза роли (`type=system`) — документы, не волеизъявление: не сканируются, даже если их
    автор — сама активность (до «вызова по имени без молчания» спасала клетка «И»; трасса 110 §9)."""

    def test_own_right_is_not_a_call(self):
        from kernel.entities.meta import AREA_GLOBAL
        message_id = self.say(self.agent_id, 'tool: read_file\narguments:\n  path:\n    constraint: |\n'
                                             '      assert: const.true\n', meta=[(AREA_GLOBAL, 'type', 'tool')])
        self.assertEqual(self.launched(), [])
        self.assertEqual(list(self.replies(message_id)), [])

    def test_own_role_prose_is_not_a_call(self):
        from kernel.entities.meta import AREA_GLOBAL
        message_id = self.say(self.agent_id, 'You are the role.\n\ntool: read_file\npath: a.txt',
                              meta=[(AREA_GLOBAL, 'type', 'system')])
        self.assertEqual(self.launched(), [])
        self.assertEqual(list(self.replies(message_id)), [])


# --- §2.3: закрытое размышление — не кандидат ---------------------------------------------------------------------

class ThinkingTest(ContractCase):
    def test_draft_in_closed_thinking_and_the_call_in_text_give_one_run(self):
        draft = self.print_call('read_file', (('path', 'a.txt'),))
        message_id = self.say(self.agent_id, f'<think>Напишу:\n{draft}\n</think>\n{draft}')
        self.assertEqual(len(self.launched()), 1)
        self.assertEqual(self.notes(message_id), [], 'о черновике в размышлении не спрашивают')

    def test_draft_only_in_closed_thinking_is_nothing(self):
        draft = self.print_call('read_file', (('path', 'a.txt'),))
        message_id = self.say(self.agent_id, f'<think>{draft}</think>Готово.')
        self.assertEqual(self.launched(), [])
        self.assertEqual(list(self.replies(message_id)), [])


# --- §2.5–§2.6: реплики без автора с подписью парсера; решение в трассу -------------------------------------------

class AuthorAndTraceTest(ContractCase):
    def test_parser_reply_has_no_author_and_a_from_label(self):
        message_id = self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
        notes = self.notes(message_id)
        self.assertEqual(len(notes), 1)
        self.assertIsNone(notes[0].author, 'реплика распознавателя — не слова самого агента')
        label = self.meta_of(notes[0]).get('inference.from')
        self.assertIsInstance(label, str)
        self.assertTrue(label)

    def test_every_call_is_decided_in_the_trace(self):
        self.say(self.agent_id, self.print_call('read_file', (('path', 'a.txt'),)))
        self.say(self.agent_id, 'tool: create_document\ncontent: Текст.')
        decided = self.decided()
        self.assertEqual(len(decided), 2)
        payloads = [str(entry.payload) for entry in decided]
        self.assertIn('read_file', payloads[0])
        self.assertIn('create_document', payloads[1])
