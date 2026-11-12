# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля защиты от зацикливаний, этап 3 — размышления (ТЗ `TZ_loop_guard_12_11` §3–§4, §14; решения владельца
12.11: В1 «в» — кружение мысли только в журнал, неточный анализ — после `analysis_after_tokens`; №3 — закрытие
размышлений там, где провайдер умеет продолжение, иначе пломба).

- D5 (кружение в размышлениях): маркеры переключения и «пришёл к ответу — передумал»; стоковая политика — только
  журнал, лечения нет. Короткое размышление не анализируется вовсе; длинное законное — тишина.
- D4 (бедный словарь): только подозрение в журнал.
- Ветка политики `think` (`policies/think_close.yaml`): подтверждённая петля размышлений — обрыв и закрытие
  размышления (`force_close_think`): размышление обрезано до последней финализации (точный повтор — до первого
  вхождения), мостик в поле ответа, модель доделывает ответ продолжением. Модель продолжать не умеет — пломба.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.loop_guard._support import LoopGuardStandCase

FINAL = 'Final: the value is 42.'


def circling(rounds=40):
    """Размышление по кругу: «ответ такой-то — подожди, нет» с разными числами (точного повтора нет)."""
    return ''.join(f'The answer is {n * 7}. Wait, maybe that is wrong, let me check item {n} again with another '
                   f'idea about the value {n * 13 + 5}. ' for n in range(1, rounds + 1))


def legit_thinking(sentences=60):
    """Длинное законное размышление: разные предложения, одно «Wait»."""
    parts = [f'Step {n}: the function number {n} reads field {n * 3} and writes cell {n * 11} of the table. '
             for n in range(1, sentences + 1)]
    parts[20] = 'Wait, the table has a header row, so cells shift by one. '
    return ''.join(parts)


def poor_vocabulary(words=900):
    """Бедный словарь без точного повтора: пять слов в псевдослучайном порядке."""
    vocabulary = ('go', 'stop', 'left', 'right', 'up')
    value = 1992
    out = []
    for _ in range(words):
        value = (value * 1103515245 + 12345) % (1 << 31)
        out.append(vocabulary[(value >> 16) % len(vocabulary)])
    return ' '.join(out) + '.'


def model_card(style='autoprefill'):
    return f'\n[models.dummy-model]\ncontinuation_style = "{style}"\n'


class ThinkCase(LoopGuardStandCase):
    OVERRIDES = {('generation', 'chunk_tokens'): 16}

    def notes(self, detector):
        return [str(n.payload) for n in self.calibration() if f'детектор {detector} ' in str(n.payload)]

    def thinking_of(self, message):
        return ''.join(chunk.text for chunk in message.chunks if self.field_of(chunk) == 'thinking')

    def content_of(self, message):
        return ''.join(chunk.text for chunk in message.chunks if self.field_of(chunk) == 'content')


class CirclingIsOnlyLoggedTest(ThinkCase):
    SCRIPT = ([{'thinking': circling()}, {'content': FINAL}],)

    async def test_circling_thought_goes_to_the_log_and_is_not_treated(self):
        agent = self.agent()
        self.add(agent, 'what is the value?')
        await self.settle(agent)
        await self.quiet()
        notes = self.notes('think')
        self.assertTrue(notes, 'кружение замечено и записано')
        self.assertTrue(any('уровень confirmed' in note for note in notes), notes)
        self.assertTrue(all('решение note' in note for note in notes), 'только журнал (решение владельца В1)')
        self.assertEqual(self.treated(), [])
        self.assertEqual(self.fills(agent), [])
        self.assertEqual(self.content_of(self.answers(agent)[0]), FINAL, 'ответ не тронут')
        self.assertEqual(len(self.requests), 1)


class ShortThinkingIsNotAnalysedTest(ThinkCase):
    SCRIPT = ([{'thinking': circling(8)}, {'content': FINAL}],)

    async def test_short_thinking_is_below_the_analysis_threshold(self):
        agent = self.agent()
        self.add(agent, 'what is the value?')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(self.notes('think'), [], 'неточный анализ — только после analysis_after_tokens')


class LegitThinkingTest(ThinkCase):
    SCRIPT = ([{'thinking': legit_thinking()}, {'content': FINAL}],)

    async def test_long_legit_thinking_is_silent(self):
        agent = self.agent()
        self.add(agent, 'map the table')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(self.notes('think'), [])
        self.assertEqual(self.treated(), [])


class PoorVocabularyTest(ThinkCase):
    SCRIPT = ([{'content': poor_vocabulary()}],)

    async def test_poor_vocabulary_is_a_suspicion_only(self):
        agent = self.agent()
        self.add(agent, 'where to go?')
        await self.settle(agent)
        await self.quiet()
        notes = self.notes('diversity')
        self.assertTrue(notes, 'бедный словарь замечен')
        self.assertTrue(all('решение note' in note for note in notes))
        self.assertEqual(self.treated(), [])
        self.assertEqual(self.fills(agent), [])


class ForceCloseCase(ThinkCase):
    #: Размышление виснет, пока страж его не оборвёт; второй ход — продолжение после мостика.
    SCRIPT = ([{'thinking': circling()}, {'stall': 5}], [{'content': FINAL}])

    def agent_on_think_close(self):
        return self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'think_close'),))


class ForceCloseTest(ForceCloseCase):
    SETTINGS_TAIL = model_card()

    async def test_circling_thinking_is_closed_and_the_answer_continues(self):
        agent = self.agent_on_think_close()
        self.add(agent, 'what is the value?')
        ok = await self.wait_for(lambda: self.answers(agent) and self.content_of(self.answers(agent)[0]).endswith(FINAL)
                                 and self.meta_of(self.answers(agent)[0]).get('inference.token_receiving') is False,
                                 10.0)
        self.assertTrue(ok, self.dump(agent))
        answer = self.answers(agent)[0]
        thinking = self.thinking_of(answer)
        self.assertLess(len(thinking), len(circling()), 'размышление обрезано')
        self.assertRegex(thinking, r'The answer is \d+\.$', 'обрезано по концу фразы последней финализации')
        content = self.content_of(answer)
        self.assertGreater(len(content), len(FINAL), 'мостик в поле ответа перед продолжением')
        self.assertNotIn('wait', content[:-len(FINAL)].lower(), 'мостик без слов переключения')
        self.assertEqual(self.fills(agent), [], 'пломбы нет: размышление закрыто')
        self.assertTrue(self.request()['continuation'], 'продолжение полуответа')
        self.assertEqual(len(self.answers(agent)), 1, 'доделан тот же ответ')


class ExactThinkingLoopTest(ForceCloseCase):
    SETTINGS_TAIL = model_card()
    LOOP = 'Let me check the configuration file once more. '
    SCRIPT = ([{'thinking': 'First I open it. ' + LOOP * 14}, {'stall': 5}], [{'content': FINAL}])

    async def test_an_exact_loop_in_thinking_is_cut_and_closed(self):
        agent = self.agent_on_think_close()
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: self.answers(agent) and self.content_of(self.answers(agent)[0]).endswith(FINAL),
                                 10.0)
        self.assertTrue(ok, self.dump(agent))
        thinking = self.thinking_of(self.answers(agent)[0])
        self.assertEqual(thinking.count(self.LOOP.strip()), 1, f'повтор вырезан до первого вхождения: {thinking!r}')
        self.assertEqual(self.fills(agent), [])


class NoContinuationFallbackTest(ForceCloseCase):
    """Модель продолжать не умеет (карточка без способа): вместо закрытия — пломба, о замене сказано."""

    async def test_without_continuation_a_fill_is_used(self):
        agent = self.agent_on_think_close()
        self.add(agent, 'what is the value?')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        fallbacks = self.notifications(self.kernel, 'loop_guard.treatment_fallback')
        self.assertTrue(any('force_close_think' in str(n.payload) for n in fallbacks), fallbacks)


class UnknownBranchTest(ThinkCase):
    """Ветка лестницы, которой детекторы не называют, — политика негодна (ERROR), модуль живёт на остальных."""

    def load_modules(self):
        import os
        import tests.stand.loop_guard._support as support
        original = support.load_modules

        def with_bad_policy(kernel, folder, table):
            with open(os.path.join(folder, 'loop_guard', 'policies', 'odd.yaml'), 'w', encoding='utf-8') as stream:
                stream.write('extends: balanced\nmeta: {name: odd}\nbranches:\n  nope:\n    - - {do: stop}\n')
            return original(kernel, folder, table)
        support.load_modules = with_bad_policy
        try:
            super().load_modules()
        finally:
            support.load_modules = original

    async def test_an_unknown_branch_is_refused(self):
        errors = self.notifications(self.kernel, 'loop_guard.policy_invalid')
        self.assertTrue(any('branches.nope' in str(n.payload) for n in errors), errors)
        self.assertNotIn('odd', self.guard_state.POLICIES)
        self.assertIn('think_close', self.guard_state.POLICIES)
