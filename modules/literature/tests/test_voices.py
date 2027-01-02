# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Checks on short readings, including turning points of Seven Years Until Monday."""
from unittest import TestCase

from modules.literature.voice_report import describe
from modules.literature.voices import Page, coverage, turns


def draft(text, language='ru'):
    return Page(text.encode('utf-8'), f'@voices port.01 {language} N L S\nA conversation.'.encode('utf-8'))


def note(voices, **kw):
    return dict(at='L1', choice='Asks directly.', exit='He stays.', next='How long?',
                scenes=[dict(id='E7', context='private', voices=voices)], **kw)


class SpeechTest(TestCase):
    def test_returning_speaker_and_vocative(self):
        # ch. 12, §§95–109. Narrative paragraphs abridged. Alternation gets 8 of 9 wrong.
        page = draft('''— Лука, ты мне прежде помоги…
Она хотела попросить убрать со стола.
— Я боюсь одна оставаться.
Он снял шляпу.
— А я хотел, чтоб ты со мной пошла.
— Я бы пошла.
Постояли у двери и вернулись в кухню.
К ужину постелили скатерть.
— Мне теперь левой рукой есть? — спросил Лука.
Она передвинулась ещё на одно место. Он за ней.
— А если компьютер выключат? — спросила Неда.
Лука положил вилку.
— Ковач, что такое компьютер?
— Ты не знаешь?
— Нет.''')
        record = note({'L>N': ['L15', 'L13', 'L9', 'L5'], 'N>L': ['L1', 'L3', 'L6', 'L11', 'L14']})
        _, rows = turns(page, record)
        self.assertEqual(''.join(t.who for t in rows), 'NNLNLNLNL')
        self.assertEqual(rows[4].speech, 'Мне теперь левой рукой есть?')
        self.assertEqual(rows[5].speech, 'А если компьютер выключат?')
        stats = describe(rows, page.cast, 'N')
        self.assertEqual(stats['profiles']['N']['longest_consecutive_turns'], 2)
        self.assertEqual(stats['by_context'][0]['listener'], 'L')
        self.assertEqual(stats['by_context'][0]['with_question'], 2)
        self.assertEqual(stats['by_context'][0]['with_ellipsis'], 1)
        self.assertEqual(coverage(rows)['by_kind'], {'personal': 9})

    def test_interruption_and_thought(self):
        page = draft('— Сегодня уже суббота, — сказала она. — Полдня как закрылись.\n«Неужели?»')
        parts, rows = turns(page, note({'N': ['L1'], 'thought': ['L2']}))
        self.assertEqual(len(parts['L1']), 2)
        self.assertEqual(rows[0].speech, 'Сегодня уже суббота, Полдня как закрылись.')
        self.assertEqual(describe(rows, page.cast, None)['profiles']['N']['words'], 6)
        self.assertEqual(coverage(rows)['by_kind'], {'personal': 1, 'thought': 1})

    def test_hard_breaks_in_one_paragraph(self):
        page = draft('— Лука, можно я к тебе сегодня приеду? Ты меня возьмёшь с собой на эти два дня?  \r\n'
                     '— А что ты там будешь делать, Неда?  \r\n— Я думала, ничего.')
        _, rows = turns(page, note({'N': ['L1', 'L3'], 'L': ['L2']}))
        self.assertEqual([x.who for x in rows], ['N', 'L', 'N'])
        self.assertEqual(describe(rows, page.cast, 'N')['profiles']['N']['sentence_words_approx']['longest'], 9)

    def test_english_quote_interruptions_and_continuation(self):
        page = draft('“He said ‘Go’,” she said. “Do you remember?”\n\n“Wait for me.\n\n“I am coming too.”', 'en')
        _, rows = turns(page, note({'S': ['L1'], 'L': ['L3', 'L5']}, joins=[['L3', 'L5']]))
        self.assertEqual([t.speech for t in rows], ['He said ‘Go’, Do you remember?', 'Wait for me. I am coming too.'])
        self.assertEqual(rows[1].keys, ('L3', 'L5'))

    def test_two_speakers_and_a_missed_voice(self):
        page = draft('"Fine." "No!"\nMAX: Try again.', 'en')
        record = note({'N': ['L1a'], 'S': ['L1b'], 'L': ['L2']}, cuts={
            'L1a': [['Fine.', 'Fine.']], 'L1b': [['No!', 'No!']], 'L2': [['Try', 'again.']]})
        _, rows = turns(page, record)
        self.assertEqual([(t.who, t.speech) for t in rows], [('N', 'Fine.'), ('S', 'No!'), ('L', 'Try again.')])

    def test_conflicts_and_invalid_ids_fail_loudly(self):
        page = draft('— Нет. Нет.\n— Да!\n— А он?')
        for record in (note({'X': ['L1']}), note({'N>X': ['L1']}), note({'hidden.X': ['L1']}),
                       note({'N': ['L0']}), note({'L': ['L1', 'L1']}), note({'L': ['L1'], 'N': ['L1']}),
                       note({'N': ['L1', 'L2', 'L3']}, joins=[['L1', 'L3']]),
                       note({'N': ['L1', 'L3'], 'S': ['L2']}, joins=[['L1', 'L2']]),
                       note({'L': ['L1']}, cuts={'L1': [['Нет', 'Нет']]}),
                       note({}, cuts={'L1a': [['—', 'Нет. Нет.']], 'L1b': [['Нет. Нет.', 'Нет. Нет.']]})):
            with self.subTest(record=record), self.assertRaises(ValueError):
                turns(page, record)

    def test_explicit_partial_coverage_and_no_shift(self):
        page = draft('— Yes.\n— No.\n— Why?', 'en')
        data = note({'N': ['L1'], 'S': ['L3']})
        with self.assertRaisesRegex(ValueError, 'L2'):
            turns(page, data)
        data['gaps'] = 'L2 cannot be placed.'
        _, rows = turns(page, data)
        self.assertEqual(rows[2].who, 'S')
        self.assertEqual(coverage(rows)['unresolved'], 1)
        self.assertEqual(describe(rows, page.cast, None)['declared_speakers'], 2)

    def test_special_cases_stay_out_of_statistics(self):
        names = ('unknown', 'conflict', 'group', 'quote', 'thought', 'letter', 'hidden', 'hidden.N', 'narration')
        page = draft('— Кто?\n'*len(names))
        _, rows = turns(page, note({key: [f'L{n}'] for n, key in enumerate(names, 1)}))
        self.assertEqual(coverage(rows)['unresolved'], 2)
        self.assertEqual(describe(rows, page.cast, None)['profiles'], {})

    def test_stable_window_and_ordinary_dash(self):
        page = draft('— Он — мой брат.\n'+'свет '*1210+'\n'+'тень '*1150)
        self.assertIn('⟦Он — мой брат.⟧', page.window('L1'))
        self.assertIn('Continue with start=L3', page.window('L1'))
        self.assertIn(f'End {page.revision}', page.window('L3'))
        with self.assertRaises(ValueError):
            page.window('L99')
        with self.assertRaises(ValueError):
            draft('@voices port.01 ru N L\n— Не для печати.')

    def test_page_markup_stays_out_of_publication(self):
        with self.assertRaisesRegex(ValueError, 'preview'):
            draft(draft('— Ты придёшь?').window('L1'))

    def test_less_frequent_speaker_can_be_checked_by_id(self):
        names = [f'K{i}' for i in range(10)]
        page = Page(('— Hello!\n'*11).encode(), ('@voices book.1 en '+' '.join(names)+'\nA party.').encode())
        speakers = {k: [f'L{n}'] for n, k in enumerate(names, 1)}
        speakers['K9'].append('L11')
        _, rows = turns(page, note(speakers))
        result = describe(rows, names, None)
        self.assertIn('K9', result['profiles'])
        self.assertIn('K8', result['more_speakers'])
        self.assertEqual(describe(rows, names, 'K8')['profiles']['K8']['turns'], 1)

    def test_silent_unit(self):
        page = draft('К концу месяца листья опали.')
        _, rows = turns(page, dict(at='L1', choice='Skipped a month.', exit='They moved.', next='Where?', scenes=[]))
        self.assertEqual(coverage(rows)['turns'], 0)
