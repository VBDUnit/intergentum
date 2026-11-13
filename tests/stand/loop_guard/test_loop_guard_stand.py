# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля защиты от зацикливаний, этап 1 (ТЗ `TZ_loop_guard_12_11` §13): корпус законных текстов — тишина;
петля в потоке — обрыв, обрезка до первого вхождения, пломба, новая генерация; рецидив — второй такт, третий — стоп;
литеральный ряд, одинаковые сообщения подряд, вызов тула по кругу; стук; режим «только смотреть»; выключатель агента;
негодная политика; стадии для окна.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.activities import MessagePayload
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR
from tests.stand.inference._support import TESTER, as_module
from tests.stand.loop_guard._support import COUNT, MODULE, LoopGuardStandCase
from tests.stand.loop_guard.corpus import CORPUS

LOOP = 'Let me check the configuration file once more. '
HEALED_ANSWER = 'The configuration is valid, nothing to change.'


class SilentCorpusTest(LoopGuardStandCase):
    SCRIPT = tuple([{'content': text}] for text in CORPUS)

    async def test_legit_texts_are_never_treated(self):
        agent = self.agent()
        for index in range(len(CORPUS)):
            self.add(agent, f'task {index}')
            await self.settle(agent, index + 1)
        await self.quiet()
        self.assertEqual(self.treated(), [], 'на законном тексте — ни одного лечения')
        self.assertEqual(self.fills(agent), [])
        self.assertIsNone(self.stage(agent))
        self.assertEqual(len(self.requests), len(CORPUS), 'лишних генераций нет')


class SilentCorpusFineStreamTest(LoopGuardStandCase):
    """Тот же корпус, но потоком по 3 и по 7 символов — как токены живой модели: ряд `────` без пробелов подолгу стоит в
    конце потока, и детектор не должен принять его за петлю."""

    async def test_legit_texts_in_small_portions_are_never_treated(self):
        for portion in (3, 7):
            for index, text in enumerate(CORPUS):
                with self.subTest(portion=portion, text=index):
                    agent = self.agent()
                    self.stream(agent, text, portion=portion)
                    await self.quiet(0.05)
                    self.assertEqual(self.fills(agent), [], text[:120])
        await self.quiet()
        self.assertEqual(self.treated(), [], [str(n.payload) for n in self.treated()][:3])


class FineStreamLoopTest(LoopGuardStandCase):
    """Петля потоком по 3 символа ловится так же, как по словам."""

    async def test_a_loop_in_small_portions_is_caught(self):
        agent = self.agent()
        self.stream(agent, 'First I open it. ' + LOOP * 14, portion=3, finish=False)
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))


class SameShortAnswersTest(LoopGuardStandCase):
    SCRIPT = ([{'content': 'ok'}],)

    async def test_the_same_answer_to_different_questions_is_not_a_loop(self):
        agent = self.agent()
        for index, question in enumerate(('is it saved?', 'is it sent?', 'is it done?', 'is it closed?')):
            self.add(agent, question)
            await self.settle(agent, index + 1)
        await self.quiet()
        self.assertEqual(self.treated(), [])


class StreamLoopTest(LoopGuardStandCase):
    SCRIPT = ([{'content': 'First I open it. ' + LOOP * 14}], [{'content': HEALED_ANSWER}])

    async def test_a_loop_is_cut_and_the_agent_answers_anew(self):
        agent = self.agent()
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: len(self.answers(agent)) == 2 and self.text_of(self.answers(agent)[1])
                                 == HEALED_ANSWER and self.meta_of(self.answers(agent)[1]).get(
                                     'inference.token_receiving') is False, 10.0)
        self.assertTrue(ok, self.dump(agent))
        looped = self.text_of(self.answers(agent)[0])
        self.assertEqual(looped.count(LOOP.strip()), 1, f'повтор вырезан, первое вхождение осталось: {looped!r}')
        self.assertTrue(looped.startswith('First I open it.'))
        fills = self.fills(agent)
        self.assertEqual(len(fills), 1, 'одна пломба')
        meta = self.meta_of(fills[0])
        self.assertIs(meta.get('no_forward'), True)
        self.assertEqual(meta.get('inference.author_override'), 'user')
        self.assertTrue(meta.get('inference.from'))
        self.assertEqual(self.agent_meta(agent, COUNT), 1, 'счётчик ситуаций зацикливания')
        regulations = [m for m in self.feed(agent) if 'sampling.temperature_delta' in self.text_of(m)
                       or any('temperature_delta' in str(v) for v in self.meta_of(m).values())]
        self.assertTrue(regulations, 'надбавка температуры — регулировкой инференса')
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(self.stopped())


LONG_PARAGRAPH = ('The concierge read the report from its child carefully and noticed the two scanned receipts at the end. '
                  'It decided not to bother the operator with them yet and created a second helper whose role included '
                  'the image tools. That helper read both scans in under a minute. One receipt was for a printer '
                  'cartridge, the other for a team lunch, and neither had anything to do with the suppliers. The '
                  'concierge noted that in a single line, checked the totals against the table once more, compared the '
                  'two currencies, wrote down the three invoices without a due date, and only then started to put the '
                  'final answer together for the operator, keeping every number exactly as the bookkeeper had found it.')


class LongParagraphLoopTest(LoopGuardStandCase):
    """Абзац длиннее окна посимвольного поиска (~700 символов, пять копий — больше 3500): петля ловится поиском по
    предложениям и вырезается целиком, первое вхождение остаётся."""
    SCRIPT = ([{'content': 'Here is the plan.\n\n' + ('\n\n' + LONG_PARAGRAPH) * 9}], [{'content': HEALED_ANSWER}])
    GUARD = {('window', 'stream_chars'): 2048}

    async def test_a_long_paragraph_loop_is_caught_and_cut(self):
        agent = self.agent()
        self.add(agent, 'summarise the day')
        ok = await self.wait_for(lambda: len(self.answers(agent)) == 2, 10.0)
        self.assertTrue(ok, self.dump(agent))
        looped = self.text_of(self.answers(agent)[0])
        self.assertEqual(looped.count(LONG_PARAGRAPH), 1, f'одна копия абзаца: {len(looped)} символов')
        self.assertEqual(len(self.fills(agent)), 1)


class TwoLongParagraphsAreNotALoopTest(LoopGuardStandCase):
    """Длинный абзац дважды подряд — не петля (подтверждение — от пяти повторов)."""
    SCRIPT = ([{'content': 'Here is the plan.\n\n' + ('\n\n' + LONG_PARAGRAPH) * 2 + '\n\nThat is all.'}],)

    async def test_two_copies_are_silent(self):
        agent = self.agent()
        self.add(agent, 'summarise the day')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(self.treated(), [])


class RelapseStopTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}],)

    async def test_relapses_climb_the_whole_ladder_and_stop_the_agent(self):
        """balanced: короткая пломба → длинная пломба → перезапуск шага → смена подхода (сверло на потолке не помогло)
        → остановка. Каждый такт кроме последнего даёт новую генерацию."""
        agent = self.agent()
        long_fills = []

        def record(payload):
            for _activity, message in getattr(payload, 'items', ()) or ((payload.activity_id, payload.message),):
                if message is not None and message.meta.find_visible('loop_guard.incident')[0]:
                    long_fills.append(sum(len(chunk.text) for chunk in message.chunks_non_atomic()
                                          if hasattr(chunk, 'text')))
            return None
        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', record, module='watcher')
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: bool(self.stopped()), 20.0)
        self.assertTrue(ok, 'последний такт — остановка')
        await self.wait_for(lambda: not self.kernel.activities.kernel_activity_exists_atomic(agent), 5.0)
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(agent))
        self.assertEqual(len(self.requests), 5, 'четыре такта лечения — четыре новые генерации, пятый — стоп')
        self.assertEqual(len(long_fills), 3, 'пломбы: короткая, длинная, смена подхода (перезапуск — без пломбы)')
        self.assertGreater(long_fills[1], 3000, 'длинная пломба — около тысячи токенов')
        self.assertTrue(self.notifications(self.kernel, 'loop_guard.situational_loop'), 'ситуационная петля названа')


class LiteralTest(LoopGuardStandCase):
    SCRIPT = ([{'content': 'Wait' + '!' * 200}], [{'content': HEALED_ANSWER}])

    async def test_a_single_character_run_is_cut(self):
        agent = self.agent()
        self.add(agent, 'go')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        await self.wait_for(lambda: len(self.answers(agent)) == 2, 10.0)
        self.assertLess(self.text_of(self.answers(agent)[0]).count('!'), 64)


class MonologueTest(LoopGuardStandCase):
    async def test_the_same_own_message_three_times_in_a_row(self):
        agent = self.agent()
        first = self.add(agent, 'I will now restart the server.', author=agent)
        self.add(agent, 'I will now restart the server.', author=agent)
        self.add(agent, 'I will now restart the server.', author=agent)
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        own = [m for m in self.feed(agent) if m.author == agent and 'inference.token_receiving' not in self.meta_of(m)]
        self.assertEqual([m.id for m in own], [first], 'копии удалены, первое осталось')


class ToolLoopTest(LoopGuardStandCase):
    async def test_the_same_call_with_the_same_result(self):
        agent = self.agent()
        for _ in range(3):
            self.put_slot(agent, agent, tool='read_file', args=(('path', 'a.txt'),), chunks=(TextChunk('empty'),))
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))

    async def test_a_treated_tool_loop_is_not_judged_again_by_later_messages(self):
        """Тройки вызова в кольце остаются, но новые сообщения без вызова тула их не пересуживают: иначе каждая
        следующая реплика здорового агента была бы рецидивом, и лестница дошла бы до остановки (трасса sardine)."""
        agent = self.agent()
        for _ in range(3):
            self.put_slot(agent, agent, tool='read_file', args=(('path', 'a.txt'),), chunks=(TextChunk('empty'),))
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        await self.quiet(0.5)
        for text in ('The file is empty, so I will create it.', 'Creating the file now.', 'Done, the file exists.'):
            self.add(agent, text, author=agent)
        await self.quiet(0.5)
        tools = [str(n.payload) for n in self.calibration() if 'детектор tools ' in str(n.payload)]
        self.assertEqual(sum('решение open' in note for note in tools), 1, tools)
        self.assertFalse(any('решение escalate' in note for note in tools), tools)
        self.assertEqual(len(self.fills(agent)), 1, 'рецидива не было — пломба одна')
        self.assertFalse(self.stopped())

    async def test_polling_with_a_changing_result_is_progress(self):
        agent = self.agent()
        for percent in (10, 40, 70, 100):
            self.put_slot(agent, agent, tool='status', args=(('job', '7'),), chunks=(TextChunk(f'{percent}%'),))
        await self.quiet(0.5)
        self.assertEqual(self.treated(), [])


class ReportTest(LoopGuardStandCase):
    async def test_a_report_treats_at_once(self):
        agent = self.agent()
        self.assertIs(await self.report(agent, 'call read_file a.txt'), True)
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok)
        with self.assertRaises(ValueError):
            await self.report(self.room_id)


class ObserveTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}],)
    GUARD = {('mode', 'observe'): True}

    async def test_observe_logs_what_would_be_done(self):
        agent = self.agent()
        self.add(agent, 'check the config')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(self.fills(agent), [], 'только смотреть: лечения нет')
        self.assertIsNone(self.stage(agent), 'и стадии нет')
        self.assertIn('было бы open', ' '.join(str(n.payload) for n in self.calibration()))
        self.assertEqual(len(self.requests), 1)


class DisabledAgentTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}],)

    async def test_the_switch_on_the_agent(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.disable', True),))
        self.add(agent, 'check the config')
        await self.settle(agent)
        await self.quiet()
        self.assertFalse(self.calibration())
        self.assertEqual(self.fills(agent), [])


class StagesTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}], [{'content': HEALED_ANSWER}])
    GUARD = {('stages', 'healed_hold_sec'): 1}

    async def test_the_stage_goes_looping_treating_healed_and_away(self):
        agent = self.agent()
        seen = []

        def record(payload):
            carrier = payload.carrier
            if getattr(carrier, 'id', None) == agent:
                found, stage = carrier.meta.find_visible('loop_guard.stage')
                state = stage['state'] if found else None
                if (seen or state is not None) and (not seen or seen[-1] != state):
                    seen.append(state)
            return None
        self.subscribe(self.kernel, 'after_kernel_change_activity_meta_atomic', record, module='watcher')
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: 'healed' in seen, 10.0)
        self.assertTrue(ok, seen)
        self.assertEqual(seen[:3], ['looping', 'treating', 'healed'])
        gone = await self.wait_for(lambda: seen[-1] is None, 5.0)
        self.assertTrue(gone, f'метка «вылечен» снимается: {seen}')


class BadPolicyTest(LoopGuardStandCase):
    def load_modules(self):
        import tests.stand.loop_guard._support as support
        original = support.load_modules

        def with_bad_policy(kernel, folder, table):
            with open(os.path.join(folder, MODULE, 'policies', 'broken.yaml'), 'w', encoding='utf-8') as stream:
                stream.write('meta: {name: broken}\nladder:\n  - - {do: no_such_treatment}\n')
            return original(kernel, folder, table)
        support.load_modules = with_bad_policy
        try:
            super().load_modules()
        finally:
            support.load_modules = original

    async def test_a_broken_policy_is_reported_and_skipped(self):
        errors = self.notifications(self.kernel, 'loop_guard.policy_invalid')
        self.assertTrue(errors)
        self.assertEqual(errors[0].severity, SEVERITY_ERROR)
        self.assertIn('no_such_treatment', str(errors[0].payload))
        self.assertIn('balanced', self.guard_state.POLICIES)
        self.assertNotIn('broken', self.guard_state.POLICIES)


class CheapFastTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}],)

    async def test_one_restart_then_stop(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'cheap_fast'),))
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: bool(self.stopped()), 15.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.requests), 2, 'перезапуск шага — одна новая генерация, рецидив — стоп')
        self.assertEqual(self.fills(agent) if self.kernel.activities.kernel_activity_exists_atomic(agent) else [], [])


class RestartRemovesTheAnswerTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}],)

    async def test_the_looped_answer_is_removed_and_the_step_regenerated(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'cheap_fast'),))
        born = []

        def record(payload):
            if isinstance(payload, MessagePayload) and payload.message is not None and payload.message.author == agent:
                born.append(payload.message.id)
            return None
        for event in ('after_kernel_add_message_atomic', 'after_kernel_insert_message_after_atomic'):
            self.subscribe(self.kernel, event, record, module='watcher')
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: len(self.requests) == 2 and len(born) == 2, 10.0)
        first = born[0]
        self.assertTrue(ok, 'шаг сгенерирован заново')
        if self.kernel.activities.kernel_activity_exists_atomic(agent):
            self.assertNotIn(first, [m.id for m in self.feed(agent)], 'сорвавшийся ответ убран целиком')
            self.assertEqual(self.fills(agent), [], 'перезапуск — без пломбы')
        await self.wait_for(lambda: bool(self.stopped()), 10.0)


class ChronicTest(LoopGuardStandCase):
    SCRIPT = ([{'content': LOOP * 14}], [{'content': HEALED_ANSWER}])

    async def test_the_third_incident_raises_the_base_temperature(self):
        agent = self.agent()
        with as_module(MODULE):
            self.acts.kernel_find_activity_atomic(agent).meta.set(AREA_SEMILOCAL, COUNT, 2)
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: self.agent_meta(agent, COUNT) == 3 and len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        with as_module(TESTER):
            effective = self.kernel.modules.kernel_call_module_function_non_atomic('inference', 'inference_get_effective',
                                                                                  agent)
        value, source = effective['sampling.temperature']
        self.assertEqual(source, 'agent', 'база выборки агента сдвинута его регулировкой')
        self.assertGreater(value, 0.0)


class DrillLevelsTest(LoopGuardStandCase):
    """Сверло по силе и потолок политики: прямой вызов лечений из загруженной копии модуля."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        import importlib
        self.drill = importlib.import_module(f'modules.{MODULE}.treatments.drill')
        self.base = importlib.import_module(f'modules.{MODULE}.treatments.base')
        self.detectors = importlib.import_module(f'modules.{MODULE}.detectors.base')
        self.guardkit = importlib.import_module(f'modules.{MODULE}.lib.guardkit')

    def looped(self, agent):
        return self.add(agent, 'Intro. ' + LOOP * 6, author=agent)

    async def hit(self, agent, message_id, treatment, policy_name):
        verdict = self.guardkit.Verdict('suffix', self.guardkit.CONFIRMED, 'stream',
                                        target=self.detectors.StreamTarget(message_id, 'content', len(LOOP)))
        cure = self.base.Cure(self.guard_state.CTX, agent, verdict, 1, 0, self.guard_state.POLICIES[policy_name])
        with as_module(MODULE):
            await treatment.apply(cure, None)
        return cure

    def text(self, agent, message_id):
        return next(self.text_of(m) for m in self.feed(agent) if m.id == message_id)

    async def test_keep_first_all_and_the_ceiling(self):
        agent = self.agent()
        first = self.looped(agent)
        await self.hit(agent, first, self.drill.DrillKeepFirst(), 'balanced')
        self.assertEqual(self.text(agent, first), 'Intro. ' + LOOP)
        second = self.looped(agent)
        cure = await self.hit(agent, second, self.drill.DrillAll(), 'balanced')
        self.assertEqual(self.text(agent, second), 'Intro. ', 'drill_all — и первое вхождение')
        self.assertFalse(cure.armed, 'не потолок balanced (tail) — не взведено')
        third = self.looped(agent)
        cure = await self.hit(agent, third, self.drill.DrillTail(), 'preserve_state')
        self.assertEqual(self.text(agent, third), 'Intro. ' + LOOP, 'сильнее потолка бьёт на потолке (keep_first)')
        self.assertTrue(cure.armed, 'удар на потолке взводит ситуационную петлю')
