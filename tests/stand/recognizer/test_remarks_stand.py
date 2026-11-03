# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замечания, вопросы, потуги (ТЗ 2.3 §2.14; концепт «Замечания и вопросы»; арх модуля §4 шаг 8, §8): ответ под
вызовом — только у попытки «исполнить»; вопрос и замечание — обычные сообщения в конец ленты (без автора, подпись
парсера в `inference.from` — решение владельца 03.11; для модели — реплика собеседника, отсканированы); частота
замечаний — накопитель `recognizer.remark_debt`; потуга с маркером — замечание всегда и пометка
`recognizer.malformed_suspect`; тексты вариативные."""
from kernel.entities.meta import AREA_SEMILOCAL
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import RecognizerStandCase, A, as_module

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
DEBT = 'recognizer.remark_debt'


def call(name, args='{"path": "a.txt"}'):
    return CALL.format(name=name, args=args)


class RemarksCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('read_file')
        self.register_tool('read_files')
        self.register_tool('delete_file')
        self.register_tool('delete_files', arguments=(A('paths'),))
        self.agent_id = self.agent()

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    def last(self):
        return self.feed(self.agent_id)[-1]

    def note(self):
        """Последнее сообщение ленты — замечание или вопрос: без автора, подпись парсера, реплика собеседника,
        отсканировано (решение владельца 03.11, ТЗ контракта вызова §2.5)."""
        message = self.last()
        meta = self.meta_of(message)
        self.assertIsNone(message.author)
        self.assertTrue(meta.get('inference.from'))
        self.assertEqual(meta.get('inference.author_override'), 'user')
        self.assertTrue(meta.get('recognizer.scanned'))
        self.assertNotIn('type', meta)
        self.assertNotIn('answer', meta)
        return self.text_of(message)

    def children(self):
        return self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()

    def debt(self):
        found, value = self.acts.kernel_find_activity_atomic(self.agent_id).meta.find_visible(DEBT)
        return value if found else 0


class QuestionTest(RemarksCase):
    def test_tie_asks_with_both_tools_at_the_end_of_the_feed(self):
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'read_files')
        self.say(self.agent_id, call('read_filez'))
        self.assertEqual(self.answers(), [], 'вопрос — не ответ на вызов')
        text = self.note()
        self.assertIn('read_file', text)
        self.assertIn('read_files', text)
        self.assertNotIn('<tool_call>', text, 'вопрос — без восстановленного вызова (решение владельца 02.11)')
        self.assertNotIn('a.txt', text)
        self.assertEqual(self.children(), ())

    def test_close_second_is_offered_alone(self):
        self.right(self.agent_id, 'delete_file')
        self.right(self.agent_id, 'delete_files')
        self.say(self.agent_id, call('delete_file', '{"paths": "a"}'))
        self.assertIn('delete_files', self.note())

    def test_closed_thinking_is_not_a_call(self):
        """Решение владельца 03.11 (ТЗ контракта вызова §2.3): черновик в закрытом размышлении — не вызов и не повод
        для вопроса."""
        self.right(self.agent_id, 'read_file')
        message_id = self.say(self.agent_id, '<think>' + call('read_file') + '</think>Готово.')
        self.assertEqual(self.last().id, message_id, 'ни ответа, ни вопроса')
        self.assertEqual(self.children(), ())


class AttemptTest(RemarksCase):
    def test_truncated_marker_is_a_remark_and_a_suspect(self):
        message_id = self.say(self.agent_id, '<tool_call>{"name": "read_file", "arguments": {"path": "обрыв')
        self.assertEqual(self.answers(), [])
        self.note()
        live = self.acts.kernel_get_message_atomic(self.agent_id, message_id)
        self.assertEqual(live.meta.find_visible('recognizer.malformed_suspect'), (True, True))


class DebtTest(RemarksCase):
    def test_exact_call_owes_nothing(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('read_file'))
        self.assertEqual(self.debt(), 0)
        self.assertEqual(self.meta_of(self.last()).get('answer'), True, 'после слота — ничего')

    def test_debt_reaching_one_gives_one_soft_remark_without_a_sample(self):
        """Решение владельца 02.11: замечание обтекаемое — имя тула и «внимательнее к формату», без образца вызова и
        без перечня поломок (образец модель принимала за инструкцию и зацикливалась)."""
        self.right(self.agent_id, 'read_file')
        with as_module('recognizer'):
            self.acts.kernel_find_activity_atomic(self.agent_id).meta.set(AREA_SEMILOCAL, DEBT, 0.9)
        self.say(self.agent_id, call('raed_file'))
        self.assertEqual(len(self.children()), 1, 'вызов исполнен')
        text = self.note()
        self.assertIn('raed_file', text)
        for piece in ('<tool_call>', 'a.txt', '"path"', '\n'):
            self.assertNotIn(piece, text, 'ни образца, ни перечня поломок — одна фраза')
        self.assertLess(self.debt(), 1)

    def test_small_debt_stays_silent(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('raed_file'))
        self.assertEqual(self.meta_of(self.last()).get('answer'), True)
        self.assertGreater(self.debt(), 0)

    def test_open_thinking_executes_with_a_remark(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, '<think>' + call('read_file'))
        self.assertEqual(len(self.children()), 1)
        self.note()


class TraceFirTest(RemarksCase):
    """Трасса fir 2.3: замечание о сломанной записи сбивало модель — образец без её аргументов и не в её колее, три
    одинаковых замечания на одно сообщение."""

    NAME_TAG = ('<tool_call>\n<read_file>\n<parameter=path>\na.txt\n</parameter>\n</function>\n</tool_call>')

    def notes_after(self, message_id):
        feed = self.feed(self.agent_id)
        at = next(i for i, message in enumerate(feed) if message.id == message_id)
        return [message for message in feed[at + 1:] if self.meta_of(message).get('inference.author_override') == 'user']

    def test_name_tag_call_runs_with_its_arguments(self):
        """Аргументы такого вызова разбираются (детектор — `test_detector_stand`), поэтому он исполняется."""
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, self.NAME_TAG)
        self.assertEqual(len(self.children()), 1, 'вызов с испорченным открывающим тегом исполнен')

    def test_several_broken_calls_in_one_message_give_one_remark(self):
        self.register_tool('render', arguments=(A('a'), A('b'), A('c')))
        self.right(self.agent_id, 'render')
        broken = call('render', '{}')
        message_id = self.say(self.agent_id, f'{broken}\n{broken}\n{broken}')
        self.assertEqual(self.children(), (), 'вызов без обязательных аргументов не исполняется')
        notes = self.notes_after(message_id)
        self.assertEqual(len(notes), 1, 'на одно сообщение — одно замечание')
        self.assertIn('render', self.text_of(notes[0]))


class GenderTest(RemarksCase):
    """Трасса fir 2.3: «Вызов … испорчена», «запись не тот» — подлежащее и сказуемое выбирались разными вариантами
    независимо. Проверка — по всем раскрытиям каждого шаблона русского банка."""

    FEMININE = ('испорчена', 'сломана', 'кривая', 'её пришлось', 'несла', 'была с', 'заменена', 'подменена',
                'написана', 'не та,')
    MASCULINE = ('испорчен ', 'испорчен.', 'испорчен,', 'сломан ', 'сломан.', 'сломан:', 'сломан,', 'кривой',
                 'его пришлось', 'нёс', 'был с', 'заменён', 'подменён', 'написан ', 'написан.', 'не тот,')

    def expansions(self, template):
        """Все раскрытия вариантов `{a|b}` (вложенность допустима); параметры без `|` остаются как есть."""
        results = ['']
        i = 0
        while i < len(template):
            if template[i] == '{':
                depth, j = 1, i + 1
                while depth:
                    depth += {'{': 1, '}': -1}.get(template[j], 0)
                    j += 1
                inner = template[i + 1:j - 1]
                options, depth, start = [], 0, 0
                for k, char in enumerate(inner):
                    depth += {'{': 1, '}': -1}.get(char, 0)
                    if char == '|' and depth == 0:
                        options.append(inner[start:k])
                        start = k + 1
                options.append(inner[start:])
                if len(options) == 1 and '{' not in inner:
                    pieces = ['{' + inner + '}']                     # параметр, не варианты
                else:
                    pieces = [piece for option in options for piece in self.expansions(option)]
                results = [head + piece for head in results for piece in pieces]
                i = j
            else:
                results = [head + template[i] for head in results]
                i += 1
        return results

    def test_subject_and_predicate_agree_in_every_expansion(self):
        import os
        import tomllib
        from tests.stand.recognizer._support import SOURCE_DIR
        with open(os.path.join(SOURCE_DIR, 'banks', 'ru.toml'), 'rb') as handle:
            bank = tomllib.load(handle)['texts']
        wrong = []
        for key, template in bank.items():
            for text in self.expansions(template):
                lower = text.lower()
                if (lower.startswith('вызов') or lower.startswith('формат')) and any(w in lower for w in self.FEMININE):
                    wrong.append((key, text))
                if lower.startswith('запись') and any(w in lower for w in self.MASCULINE):
                    wrong.append((key, text))
        self.assertEqual(wrong, [])


class SoftBankTest(GenderTest):
    """Решение владельца 02.11: ни одно раскрытие замечаний и вопросов не учит «как писать» — ни образца, ни
    «пиши так». Решение 03.11 (ТЗ контракта вызова §2.2): образец — только шаблон `remark.sample`, и он прикладывается
    лишь после серии ошибок; остальные замечания называют факт."""

    SAMPLE_KEY = 'remark.sample'

    ADVICE = ('образц', 'правильно так', 'правильная запись', 'пиши вызов', 'пиши вызовы', 'по образцу',
              'sample', 'correct form', 'correct call', 'like this', 'this way', 'write calls', 'write the call')

    def test_no_expansion_teaches_how_to_write(self):
        import os
        import tomllib
        from tests.stand.recognizer._support import SOURCE_DIR
        wrong = []
        for language in ('ru', 'en'):
            with open(os.path.join(SOURCE_DIR, 'banks', f'{language}.toml'), 'rb') as handle:
                bank = tomllib.load(handle)['texts']
            for key, template in bank.items():
                if not (key.startswith('remark') or key == 'question') or key == self.SAMPLE_KEY:
                    continue
                for text in self.expansions(template):
                    if any(word in text.lower() for word in self.ADVICE):
                        wrong.append((language, key, text))
        self.assertEqual(wrong, [])


class VariantsTest(RemarksCase):
    async def test_texts_vary(self):
        texts = self.code('texts')
        texts.text('question', options='read_file')             # первое обращение ставит доливку очереди
        await wait_until_async(lambda: texts.ready('question'))
        seen = {texts.text('question', options='read_file') for _ in range(30)}
        self.assertGreater(len(seen), 1, 'одинаковый текст вырабатывает у модели привычку его не замечать')
        self.assertTrue(all('read_file' in item for item in seen))
