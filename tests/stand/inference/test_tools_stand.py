# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы и публичные функции инференса на стенде (арх инференса §7, §8, §7.4, §7.5): пять тулов в реестре с группами и
таймаутами, ответы диагностических тулов, `open_attachment` по видимой форме чанка (своя лента, родословная, префикс
полный адрес ленты), прерывание генерации снаружи без ретрая, сведения о бюджете провайдера, запечатление уровня экономии."""
from tests._support.chunk_records import recorded_chunk
import asyncio
from pathlib import Path
import shutil

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.message import Message
from kernel.entities.activity import AgentActivityParams
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.inference._support import InferenceStandCase, MODULE, RECOGNIZER, TESTER, as_activity, as_module
from tests.stand.inference._support import module_set

TOOLS = ('finish_task', 'open_attachment', 'get_inference_info', 'get_context_length', 'count_tokens',
         'get_generation_stats')
DIAGNOSTICS = ('get_inference_info', 'get_context_length', 'count_tokens', 'get_generation_stats')


class ToolsStandCase(InferenceStandCase):
    def slot_text(self, agent, tool_activity):
        for message in self.feed(agent):
            meta = self.meta_of(message)
            if meta.get('answer') is True and message.author == tool_activity and message.chunks:
                return self.text_of(message)
        return None

    async def run_tool(self, agent, name, arguments=()):
        """Запустить тул от имени агента и дождаться заполнения его слота пересылкой (заглушка стенда)."""
        tool = self.launch(agent, name, arguments)
        self.put_slot(agent, tool, tool=name)
        ok = await self.wait_for(lambda: self.slot_text(agent, tool) is not None, 5.0)
        self.assertTrue(ok, f'слот тула {name} не заполнился: {self.dump(agent)}')
        return self.slot_text(agent, tool)

    def call(self, function, *args, kind='atomic'):
        with as_module(TESTER):
            door = getattr(self.kernel.modules, f'kernel_call_module_function_{kind}')
            return door(MODULE, function, *args)

    async def call_async(self, function, *args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args)


class RegistryTest(ToolsStandCase):
    async def test_tools_with_groups_and_an_hour_ceiling(self):
        with as_module(TESTER):
            infos = {name: self.kernel.tools.kernel_find_tool_atomic(name)[0] for name in TOOLS}
        for name in DIAGNOSTICS:
            self.assertEqual(infos[name].group, 'diagnostics', name)
        for name, info in infos.items():
            self.assertEqual(info.default_timeout, 3600, name)
            self.assertTrue(info.describe('ru') and info.describe('en'), name)

    async def test_public_functions_declare_their_classes(self):
        with as_module(TESTER):
            declared = {info.name: info.function_class
                        for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        expected = {'inference_get_provider_for': 'non_atomic', 'inference_get_context_window': 'non_atomic',
                    'inference_can_serve': 'non_atomic', 'inference_abort_generation': 'async',
                    'inference_request_generation': 'non_atomic', 'inference_continue_generation': 'non_atomic',
                    'inference_get_metrics': 'atomic', 'inference_get_provider_metrics': 'atomic',
                    'inference_get_provider_budget_info': 'atomic'}
        for name, function_class in expected.items():
            self.assertEqual(declared.get(name), function_class, name)


class DiagnosticToolsTest(ToolsStandCase):
    SETTINGS_TAIL = '[models.dummy-model]\ncontext_window = 1995\nmax_output = 905\n'

    async def test_get_inference_info_tells_provider_model_window_and_economy(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        text = await self.run_tool(agent, 'get_inference_info', (('context', 'curious'),))
        for fragment in ('dummy', 'dummy-model', '1995', '905', 'economy'):
            self.assertIn(fragment, text)

    async def test_get_context_length_counts_the_feed(self):
        agent = self.agent()
        self.add(agent, 'hello there')
        await self.settle(agent)
        text = await self.run_tool(agent, 'get_context_length')
        self.assertIn('1995', text)
        self.assertIn('%', text)

    async def test_count_tokens_counts_text_and_attachments(self):
        """ТЗ ролей исследования §5: итог, строка на текст и на вложение; вложение без анализатора токенов — «not
        counted», не ноль; текст считается той же дверью ядра, что `get_context_length`."""
        agent = self.agent()
        note = TextChunk('an attached note of several words')
        with as_module(TESTER):
            blob = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01\x02 opaque', extension='bin',
                                                                           type_hint='application/x-nothing-knows')
            expected, _ = self.kernel.multimodal.kernel_get_chunks_tokens_non_atomic((TextChunk('hello world'),))
        text = await self.run_tool(agent, 'count_tokens', (('text', 'hello world'), ('attachments', (note, blob))))
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith('total: '), text)
        self.assertIn('(not counted: 1 attachment(s))', lines[0])
        self.assertIn(f'text: {expected} tokens', lines)
        self.assertEqual(lines[2], note.attachment_reference)
        self.assertTrue(lines[3].endswith(' tokens'), text)
        self.assertIn(f'{blob.attachment_reference}\nnot counted', text)

    async def test_get_generation_stats_after_a_generation(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        text = await self.run_tool(agent, 'get_generation_stats')
        self.assertIn('TTFT', text)
        self.assertIn('generations: 1', text)

    async def test_get_generation_stats_before_any_generation_says_so(self):
        agent = self.agent()
        text = await self.run_tool(agent, 'get_generation_stats')
        self.assertIn('no generations yet', text)


class OpenAttachmentTest(ToolsStandCase):
    def load_modules(self):
        folder = Path(self.tmp_dir('attachment-modules-'))
        shutil.copytree(Path(module_set()) / MODULE, folder / MODULE)
        shutil.copytree(Path(ROOT) / 'modules' / 'files', folder / 'files',
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = folder / 'files' / 'settings.toml'
        defaults = settings.read_text(encoding='utf-8')
        settings.write_text(defaults.replace('override = ""', f'override = {self.tmp_dir()!r}', 1), encoding='utf-8')
        load_modules(self.kernel, str(folder), {name: {'critical': True} for name in (MODULE, 'files')})

    async def test_absolute_address_reads_the_requested_binary_chunk(self):
        from kernel.entities.identifiers import ChunkId
        from kernel.multimodal import AsyncSingleShotSession, Converter

        class AsText(AsyncSingleShotSession):
            async def process(self, input, parameters):
                return TextChunk(bytes(await input.read_all_async()).decode())

        agent = self.agent()
        other = self.agent()
        with as_module(TESTER):
            self.kernel.multimodal.kernel_register_effector_atomic(Converter(
                name='converter_test_attachment_to_text', session=AsText, pairs={'application/x-test': 'text/plain'},
                execution='in_process_only', routable=True, lossy=False, cost=1, max_duration=5))
            references = {}
            for owner, data in ((agent, b'own attachment'), (other, b'other attachment')):
                chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                    data, type_hint='application/x-test', extension='bin',
                    id_tail='note')
                self.acts.kernel_add_message_atomic(owner, Message((chunk,), author=self.root))
                references[owner] = chunk.attachment_reference
        await self.settle(agent)
        await self.settle(other)
        for name in (references[agent], references[agent].swapcase()):
            selected = self.acts.kernel_resolve_chunk_atomic(agent, name).chunk
            self.assertIsNotNone(selected)
            self.assertEqual(await self.run_tool(agent, 'open_attachment', (('file_id', (selected,)),)), 'own attachment')
        self.assertIsNone(self.acts.kernel_resolve_chunk_atomic(agent, references[other]).chunk)
        path = '/mnt/attachments_in_feed_as_files'
        self.assertEqual(await self.run_tool(agent, 'open_attachment', (('feed_path', f'{path}/{agent.value}/note.bin'),)),
                         'own attachment')
        self.assertIn('not found', await self.run_tool(
            agent, 'open_attachment', (('feed_path', f'{path}/{other.value}/note.bin'),)))

    async def test_case_colliding_binary_ids_report_ambiguity(self):
        from kernel.entities.identifiers import ChunkId
        agent = self.agent()
        head = ChunkId.generate().value
        with as_module(TESTER):
            chunks = tuple(recorded_chunk(self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin'), ChunkId(head + '__' + suffix))
                for suffix, data in (('QUFB', b'first'), ('QUFb', b'second')))
            self.acts.kernel_add_message_atomic(agent, Message(chunks, author=self.root))
        await self.settle(agent)
        self.assertTrue(self.acts.kernel_resolve_chunk_atomic(agent, chunks[0].id.value + '.bin').ambiguous)
        for chunk in chunks:
            self.assertIs(self.acts.kernel_resolve_chunk_atomic(agent, chunk.attachment_reference).chunk, chunk)

    def attach(self, activity_id, text, *, author=None):
        chunk = TextChunk(text)
        message = Message((chunk,), author=author)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(activity_id, message)
        return chunk.attachment_reference

    async def test_a_chunk_of_the_own_feed_opens_by_its_visible_form(self):
        agent = self.agent()
        name = self.attach(agent, 'the content of the attachment')
        await self.settle(agent)
        text = await self.run_tool(agent, 'open_attachment', (('file_id', (self.acts.kernel_resolve_chunk_atomic(agent, name).chunk,)),))
        self.assertEqual(text, 'the content of the attachment')

    async def test_the_nearest_by_lineage_is_found_upwards(self):
        name = self.attach(self.root, 'from the emitter')
        await self.settle(self.root)
        with as_activity(TESTER, self.root, self.room_id):
            agent = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
            child = self.acts.kernel_get_activity_atomic(agent)
        self.assertEqual(child.emitter_id, self.root, 'агент, рождённый корневым, — его потомок')
        text = await self.run_tool(agent, 'open_attachment', (('file_id', (self.acts.kernel_resolve_chunk_atomic(agent, name).chunk,)),))
        self.assertEqual(text, 'from the emitter')

    async def test_an_unknown_name_is_an_honest_error(self):
        agent = self.agent()
        self.assertIsNone(self.acts.kernel_resolve_chunk_atomic(agent, 'attach_missing.png').chunk)
        for items in ((), (TextChunk('one'), TextChunk('two'))):
            text = await self.run_tool(agent, 'open_attachment', (('file_id', items),))
            self.assertIn('exactly one', text)


class AbortTest(ToolsStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight nine ten'}],)
    EXTRA = {'portion_delay_sec': 0.1}
    OVERRIDES = {('generation', 'chunk_tokens'): 1}

    async def test_abort_stops_the_stream_without_retry(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks)   # первая порция пришла
        self.assertIs(await self.call_async('inference_abort_generation', agent), True)
        answer = self.answers(agent)[0]
        meta = self.meta_of(answer)
        self.assertIs(meta.get('inference.interrupted'), True)
        self.assertIs(meta.get('inference.token_receiving'), False, 'М-5 и при прерывании')
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'прерывание — воля звонящего, не сбой: ретрая нет')
        self.add(agent, 'go on')
        self.assertTrue(await self.wait_for(lambda: len(self.requests) == 2),
                        'после прерывания агент жив: новое сообщение — новая генерация (замок отпущен)')

    async def test_abort_without_a_generation_is_false(self):
        agent = self.agent()
        self.assertIs(await self.call_async('inference_abort_generation', agent), False)


class ProviderFactsTest(ToolsStandCase):
    PROVIDER = 'economy = 2'

    async def test_budget_info_of_a_provider(self):
        info = self.call('inference_get_provider_budget_info', 'dummy')
        self.assertEqual(info['name'], 'dummy')
        self.assertIn('rate_limits', info)
        with self.assertRaises(ValueError):
            self.call('inference_get_provider_budget_info', 'nobody')

    def economy(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_effective', agent)['economy_level']

    async def test_the_economy_level_is_the_provider_one_and_follows_it(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.economy(agent), (2, 'provider'), 'канон v26.57: запечатления нет — уровень провайдера')
        with as_module(TESTER):
            found, _level = self.acts.kernel_get_activity_atomic(agent).meta.try_get(AREA_GLOBAL,
                                                                                    'inference.economy_level')
        self.assertFalse(found, 'в мету агента ничего не пишется')

    async def test_a_regulated_level_wins(self):
        agent = self.agent(adjust={'economy_level': 5})
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.economy(agent), (5, 'agent'))


class EconomyDefaultTest(ToolsStandCase):
    async def test_the_default_economy_follows_the_placement(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        with as_module(TESTER):
            level, _source = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_effective', agent)['economy_level']
        self.assertEqual(level, 0, 'локальный провайдер без своего уровня — economy_default_local')


class FinishTaskAttachmentsTest(ToolsStandCase):
    """`finish_task` с вложениями (канон v26.176, ТЗ `TZ_finish_task_attachments`): аргумент `attachments` вида `chunks`;
    тело возвращает текст и следом чанки — пересылка доставит последнее сообщение агента эмиттеру вместе с вложениями.
    Только `attachments` — текст «как без ответа» (копия с пометкой), затем чанки; пустого набора чанков ядро не
    пропускает."""

    def child(self):
        with as_activity(TESTER, self.root, self.room_id):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def picture(self, agent):
        with as_module(TESTER):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG\r\n\x1a\n' + bytes(64),
                                                                           type_hint='image/png', extension='png')
            self.acts.kernel_add_message_atomic(agent, Message((TextChunk('made it'), chunk), author=agent))
        return chunk

    async def finish(self, agent, arguments):
        """Позвать `finish_task` агента и дождаться, пока пересылка (заглушка стенда) положит его последнее сообщение
        в слот эмиттера → чанки этого сообщения."""
        self.put_slot(self.root, agent, tool='create_agent')
        tool = self.launch(agent, 'finish_task', arguments)
        self.put_slot(agent, tool, tool='finish_task')

        def delivered():
            found = [m for m in self.feed(self.root) if m.author == agent and self.meta_of(m).get('answer') is True
                     and m.chunks]
            return found[0].chunks if found else None
        self.assertTrue(await self.wait_for(lambda: delivered() is not None, 5.0), self.dump(self.root))
        return delivered()

    async def test_attachments_is_an_optional_chunks_argument(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic('finish_task')
        arguments = {argument.name: argument for argument in info.arguments}
        self.assertEqual(set(arguments), {'answer', 'attachments'})
        self.assertEqual(arguments['attachments'].kind, 'chunks')
        self.assertTrue(arguments['attachments'].optional)
        self.assertIn('attachments', info.description['en'])

    async def test_answer_and_attachments_reach_the_emitter(self):
        agent = self.child()
        chunk = self.picture(agent)
        chunks = await self.finish(agent, (('answer', 'done'), ('attachments', (chunk,))))
        self.assertEqual([getattr(item, 'text', None) for item in chunks], ['done', None])
        self.assertEqual(chunks[1].body_token, chunk.body_token, 'тот же блок, по ссылке')

    async def test_answer_is_required(self):
        """Ответ обязателен (письмо сессии ролей 13.11, трассы flute и omaha): вызов без `answer` обходил право на
        него, а копия последнего сообщения уходила постановщику случайным текстом."""
        info = self.kernel.tools.kernel_get_tool_info_atomic('finish_task')
        arguments = {argument.name: argument for argument in info.arguments}
        self.assertFalse(arguments['answer'].optional)
        for language in ('ru', 'en'):
            self.assertNotIn('last message' if language == 'en' else 'последнее сообщение', info.description[language])

    async def test_only_attachments_is_refused(self):
        from kernel.tools.errors import ToolArgumentsError
        agent = self.child()
        chunk = self.picture(agent)
        with self.assertRaises(ToolArgumentsError) as caught:
            self.launch(agent, 'finish_task', (('attachments', (chunk,)),))
        self.assertIn('answer', str(caught.exception))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(agent), 'отказ запуска — агент жив')

    async def test_only_answer_is_the_echo(self):
        agent = self.child()
        chunks = await self.finish(agent, (('answer', 'just words'),))
        self.assertEqual([item.text for item in chunks], ['just words'])


class FinishTaskRefusedTest(ToolsStandCase):
    """Агент завершается, только если тело `finish_task` отработало (решение владельца 04.11, вариант (а)): тело ставит
    метку в мете своей активности; слот без метки — отказ проверки перед запуском или ошибка тела — обычный ответ, агент
    жив и видит причину."""

    child = FinishTaskAttachmentsTest.child

    async def fill(self, agent, launch_check):
        from kernel.entities.activity import ToolLaunchParams
        self.put_slot(self.root, agent, tool='create_agent')
        with as_module(RECOGNIZER):
            tool = self.acts.kernel_create_tool_activity_atomic(
                agent, ToolLaunchParams('finish_task', (('answer', 'done'),), launch_check=launch_check))
        self.put_slot(agent, tool, tool='finish_task')

        def filled():
            if not self.acts.kernel_activity_exists_atomic(agent):
                return True                              # агент уже удалён — слот заполнен и прочитан инференсом
            return [m for m in self.feed(agent) if m.author == tool and m.chunks]
        self.assertTrue(await self.wait_for(filled, 5.0))
        await asyncio.sleep(0.05)

    async def test_a_refused_launch_keeps_the_agent(self):
        async def refuse():
            return False
        agent = self.child()
        await self.fill(agent, refuse)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(agent), 'отказ проверки — не завершение агента')

    async def test_a_passed_launch_finishes_the_agent(self):
        async def allow():
            return True
        agent = self.child()
        await self.fill(agent, allow)
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(agent), 5.0), 'тело отработало — агент завершён')
