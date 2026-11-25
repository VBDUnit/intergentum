# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарии модуля автосжатия (арх `autocompress`) с настоящими модулями инференса (дамми-провайдер — окно модели) и
сжатия (тестовые политики алгоритмом, без модели): порог — сжатие диапазона без хвоста `keep_last_n`; ниже порога и
служебные комнаты — нет; неизменная лента — ноль работы; гистерезис после провала; ожидание тулов агента; пауза;
агенты, созданные не напрямую, и агенты из снимка; без модуля сжатия — предупреждение и пассивный режим.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_autocompress_stand.py` — копии
пакетов модулей в процессе тестов одни, стенд инференса уже занял свою.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import tempfile
import unittest

from kernel.entities.activity import AgentActivityParams
from kernel.entities.meta import AREA_GLOBAL
from kernel.snapshots.settings import LoadParams
from sync.async_floor import AsyncManualResetEvent
from tests._support import world
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.inference import _support as inference_stand
from tests.stand.inference._support import TESTER, InferenceStandCase, as_module

MODULE = 'autocompress'
COMPRESS = 'compress'
TABLE = {'inference': {'critical': True}, COMPRESS: {'critical': True}, MODULE: {'critical': True}}
SECONDS = 20.0
#: Длинная реплика: ~2000 символов.
LONG = 'word ' * 400
CUT = '[cut]'
POLICIES = {
    'stand_cut': f"""
meta: {{ name: stand_cut }}
extensible: false
targets:
  - meta: {{ name: tokens }}
    chunk_assertion: {{ assert: const.true }}
    tokens: true
    aggregator: {{ kind: SUM, type: int }}
    target_value: 300
phases:
  - meta: {{ name: cut }}
    max_iterations: 10
    max_useless_iterations: 3
    actions:
      - meta: {{ name: cut_middle }}
        kind: REPLACE_EACH
        chunk_assertion: {{ assert: chunk.is_text_with_length_in_range, min: 200, max: 2147483647 }}
        effector: processor_text_truncate
        parameters: {{ percent: 95, mode: middle, placeholder: "{CUT}" }}
        batch_limits:
          - analyzer: analyzer_any_constant
            parameters: {{ value: 1 }}
            aggregator: {{ kind: SUM, type: int }}
            overflow_assertion: {{ assert: num.greater_than, value: 1000 }}
""",
    'stand_fail': """
meta: { name: stand_fail }
extensible: false
targets:
  - meta: { name: tokens }
    chunk_assertion: { assert: const.true }
    tokens: true
    aggregator: { kind: SUM, type: int }
    target_value: 0
phases:
  - meta: { name: idle }
    max_iterations: 1
    max_useless_iterations: 1
    actions:
      - meta: { name: nothing }
        kind: REPLACE_EACH
        chunk_assertion: { assert: chunk.is_text_with_length_in_range, min: 2147483646, max: 2147483647 }
        effector: processor_text_truncate
        parameters: { percent: 50, mode: middle, placeholder: "x" }
        batch_limits:
          - analyzer: analyzer_any_constant
            parameters: { value: 1 }
            aggregator: { kind: SUM, type: int }
            overflow_assertion: { assert: num.greater_than, value: 1000 }
""",
}
STOCK = {
    'tick_seconds = 5.0': 'tick_seconds = 0.5',
    'threshold_tokens_abs = 0': 'threshold_tokens_abs = 1000',
    'keep_last_n = 0': 'keep_last_n = 3',
    'keep_last_percent_of_tokens = 4.6875': 'keep_last_percent_of_tokens = 0.0',
    'keep_last_min_count_tokens = 2048': 'keep_last_min_count_tokens = 0',
    'cooldown_seconds = 60': 'cooldown_seconds = 0',
    'wait_timeout = 30': 'wait_timeout = 1',
    'policy_name = ""': 'policy_name = "stand_cut"',
}
_COPIED = {}


def _with_inference():
    """Набор стенда инференса + сжатие и автосжатие; тестовые политики — в папку политик копии сжатия."""
    folder = inference_stand.module_set()
    if 'full' not in _COPIED:
        for name in (MODULE, COMPRESS):
            world.copy_tree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=world.ignore_patterns('__pycache__', 'tests'))
        for name, text in POLICIES.items():
            with open(os.path.join(folder, COMPRESS, 'policies', name + '.yaml'), 'w', encoding='utf-8') as stream:
                stream.write(text)
        _COPIED['full'] = _read(folder)
    return folder


def _alone():
    """Набор без модуля сжатия: только автосжатие."""
    if 'alone' not in _COPIED:
        import atexit
        import shutil
        folder = tempfile.mkdtemp(prefix='fmaos-autocompress-')
        atexit.register(shutil.rmtree, folder, True)
        world.copy_tree(os.path.join(ROOT, 'modules', MODULE), os.path.join(folder, MODULE),
                        ignore=world.ignore_patterns('__pycache__', 'tests'))
        _COPIED['alone'] = (folder, _read(folder))
    return _COPIED['alone'][0]


def _read(folder):
    with open(os.path.join(folder, MODULE, 'settings.toml'), encoding='utf-8') as stream:
        return stream.read()


class AutocompressCase(InferenceStandCase):
    #: Замены в настройках копии автосжатия поверх `STOCK`: «строка → строка».
    SETTINGS = {}
    ALONE = False

    async def asyncSetUp(self):
        if self.ALONE:
            folder, text = _alone(), _COPIED['alone'][1]
        else:
            folder = _with_inference()
            text = _COPIED['full']
        for old, new in {**STOCK, **self.SETTINGS}.items():
            self.assertIn(old, text)
            text = text.replace(old, new)
        with open(os.path.join(folder, MODULE, 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(text)
        self.folder = folder
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)

    def load_modules(self):
        if self.ALONE:
            load_modules(self.kernel, self.folder, {MODULE: {'critical': True}})
        else:
            load_modules(self.kernel, self.folder, TABLE)

    def code(self, name):
        return importlib.import_module(f'modules.{MODULE}.{name}')

    def quiet_agent(self, room_id=None):
        """Агент, которому инференс не отвечает (`inference.disable`): ленту пишет только тест."""
        agent = self.agent(room_id)
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        return agent

    def fill(self, agent, count, text=LONG):
        return [self.add(agent, f'{index}: {text}') for index in range(count)]

    def cut(self, agent):
        """Флаги «сообщение сжато» по ленте агента, сверху вниз."""
        return [CUT in self.text_of(message) for message in self.feed(agent)]

    def record(self, agent):
        found, record = self.code('state').CACHE.try_get(agent.value)
        return record if found else None

    async def ticks(self, count=3):
        await self.quiet(0.5 * count + 0.2)

    def codes(self):
        return [notice.code for notice in self.kernel.notifications.ring_snapshot()]


class ThresholdTest(AutocompressCase):
    async def test_feed_over_threshold_is_compressed_except_the_tail(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        flags = self.cut(agent)
        self.assertEqual(flags[-3:], [False, False, False], 'хвост keep_last_n не тронут')
        self.assertTrue(all(flags[:-3]), flags)
        self.assert_no_warnings(self.kernel)

    async def test_feed_below_threshold_is_left_alone(self):
        agent = self.quiet_agent()
        self.fill(agent, 2, 'short')
        await self.ticks()
        self.assertFalse(any(self.cut(agent)))
        self.assertIsNotNone(self.record(agent), 'агент мерян')

    async def test_short_feed_inside_the_tail_is_not_compressed(self):
        agent = self.quiet_agent()
        self.fill(agent, 3)
        await self.ticks()
        self.assertFalse(any(self.cut(agent)))
        self.assert_no_warnings(self.kernel)

    async def test_unchanged_feed_costs_nothing(self):
        agent = self.quiet_agent()
        self.fill(agent, 2, 'short')
        self.assertTrue(await self.wait_for(lambda: self.record(agent) is not None
                                            and self.record(agent).feed_generation is not None, SECONDS))
        record = self.record(agent)
        counted = record.messages
        await self.ticks()
        self.assertIs(record.messages, counted, 'лента не менялась — пересчёта не было')
        self.add(agent, 'more')
        self.assertTrue(await self.wait_for(lambda: record.messages is not counted, SECONDS))
        self.assertEqual(len(record.messages), 3)
        for message_id, value in counted.items():
            self.assertEqual(record.messages[message_id], value, 'старые сообщения — из кеша')


#: Окно дамми-модели — записью оператора (инференс с 03.11 окно без карточки не выдумывает: «неизвестно» — `None`, и
#: автосжатие берёт условное окно 128000; решение владельца, трасса porridge). Записью окно известно — 8192.
KNOWN_WINDOW = '\n[models."dummy-model"]\ncontext_window = 8192\n'


class TokenTailTest(AutocompressCase):
    SETTINGS = {key: key for key in ('keep_last_n = 0', 'keep_last_percent_of_tokens = 4.6875',
                                    'keep_last_min_count_tokens = 2048')}
    SETTINGS_TAIL = '\n[models."dummy-model"]\ncontext_window = 128000\n'

    async def test_recent_small_messages_stay_and_oversized_newest_is_compressed(self):
        agent = self.quiet_agent()
        older = self.add(agent, 'old ' * 16000)
        short = [self.add(agent, text) for text in ('stage A done', 'check B next', 'keep the original tolerances')]
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        messages = self.feed(agent)
        self.assertEqual([message.id for message in messages[1:]], short)
        self.assertEqual(messages[0].id, older)
        self.assertEqual(self.cut(agent), [True, False, False, False])

        newest = self.add(agent, 'new ' * 16000)
        self.assertTrue(await self.wait_for(lambda: self.cut(agent)[-1], SECONDS), self.dump(agent))
        self.assertEqual(self.feed(agent)[-1].id, newest)

    def test_tail_respects_token_budget_and_stops_at_uncounted_chunk(self):
        trigger = self.code('trigger')
        thresholds = self.code('state').SETTINGS.thresholds
        values = {'older': (0, 1, False), 'uncounted': (0, 0, True), 'newest': (0, 2048, False)}
        self.assertEqual(trigger._range_end(values, 8192, thresholds), 2)
        values['uncounted'] = (0, 0, False)
        self.assertEqual(trigger._range_end(values, 8192, thresholds), 1)

        values = {'older': (0, 1, False), 'newest': (0, 6000, False)}
        self.assertEqual(trigger._range_end(values, 128000, thresholds), 1)
        values['newest'] = (0, 6001, False)
        self.assertEqual(trigger._range_end(values, 128000, thresholds), 2)


class ImageTailTest(AutocompressCase):
    SETTINGS_TAIL = TokenTailTest.SETTINGS_TAIL
    SETTINGS = {**TokenTailTest.SETTINGS, 'policy_name = ""': 'policy_name = ""',
                'threshold_tokens_abs = 0': 'threshold_tokens_abs = 50000'}

    def load_modules(self):
        target = os.path.join(self.folder, 'images')
        if not os.path.isdir(target):
            world.copy_tree(os.path.join(ROOT, 'modules', 'images'), target,
                            ignore=world.ignore_patterns('__pycache__', 'tests'))
        path = os.path.join(target, 'settings.toml')
        with open(path, encoding='utf-8') as stream:
            settings = stream.read()
        with open(path, 'w', encoding='utf-8') as stream:
            # Небольшие PNG для стенда с такой же ценой в контексте, как у крупных изображений.
            stream.write(settings.replace('pixels_per_token = 750', 'pixels_per_token = 2'))
        load_modules(self.kernel, self.folder, {**TABLE, 'images': {'critical': True}})

    async def test_twenty_images_are_budgeted_and_older_images_shrink(self):
        agent = self.quiet_agent()
        image = importlib.import_module('modules.images.lib.microimg')
        ids = []
        original = []
        for shade in range(20):
            frame = image.make_frame(80, 65, 'bgra8', bytes((shade, 80, 160, 255)) * 5200)
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                image.encode_png(frame), type_hint='image/png', extension='png')
            ids.append(self.add(agent, chunks=(chunk,)))
            original.append(chunk.id)

        def tokens():
            counted = self.code('trigger').counted_messages(self.code('state').CTX, agent, {})
            return sum(tokens for _, tokens, _ in counted.values())

        self.assertEqual(tokens(), 52000)
        compressed = await self.wait_for(lambda: tokens() < 52000, SECONDS)
        self.assertTrue(compressed, [(notice.code, notice.payload) for notice in self.kernel.notifications.ring_snapshot()])
        messages = self.feed(agent)
        self.assertEqual([message.id for message in messages[-2:]], ids[-2:])
        self.assertEqual([message.chunks[0].id for message in messages[-2:]], original[-2:])
        self.assertEqual([chunk.id for message in messages for key, value in message.meta
                          if key.owner == 'compress' and key.name == 'compress.old_chunks' and value is True
                          for chunk in message.chunks], original[:-2])
        self.assertLessEqual(tokens(), 18000)   # цель 12 800 для диапазона плюс две исходные картинки по 2600


class PercentThresholdTest(AutocompressCase):
    """Без абсолютного порога: доля окна модели агента от инференса (окно — записью оператора, 8192 токена)."""
    SETTINGS_TAIL = KNOWN_WINDOW
    SETTINGS = {'threshold_tokens_abs = 0': 'threshold_tokens_abs = 0', 'threshold_percent = 80': 'threshold_percent = 10'}

    async def test_share_of_the_model_window_triggers(self):
        agent = self.quiet_agent()
        self.fill(agent, 2, 'short')
        self.assertTrue(await self.wait_for(lambda: self.record(agent) is not None
                                            and self.record(agent).window is not None, SECONDS))
        self.assertEqual(self.record(agent).window, 8192)
        self.assertFalse(any(self.cut(agent)))
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assert_no_warnings(self.kernel)


class CaptionTest(AutocompressCase):
    """Шапка ноды агента (решение архитектора 29.10): `{{original}} занято/окно`, полоса — доля окна."""
    SETTINGS_TAIL = KNOWN_WINDOW

    def caption(self, agent):
        meta = self.acts.kernel_get_activity_atomic(agent).meta
        return tuple(meta.try_get(AREA_GLOBAL, key) for key in ('gui.caption_override', 'gui.caption_progress'))

    async def test_caption_and_progress_show_the_fill_of_the_model_window(self):
        agent = self.quiet_agent()
        self.fill(agent, 2)
        self.assertTrue(await self.wait_for(lambda: self.caption(agent)[0][0], SECONDS))
        record = self.record(agent)
        (_, text), (_, progress) = self.caption(agent)
        self.assertEqual(text, '{{original}} ' + f'{round(record.total / 1000)}k/8k')
        self.assertEqual(progress, round(100 * record.total / 8192))

    def test_unknown_window_is_the_default_one_with_a_question(self):
        record = self.code('monitor').Record(False)
        record.total, record.window, record.known = 97000, 128000, False
        self.assertEqual(self.code('caption').text(record), '{{original}} 97k/(~128k?)')
        record.known = True
        self.assertEqual(self.code('caption').text(record), '{{original}} 97k/128k')
        record.running = True
        self.assertEqual(self.code('caption').text(record), '{{original}} — Compressing the context… 97k/128k')

    async def test_compressing_is_shown_while_the_mark_stands_and_blocks_a_second_run(self):
        """Метка модуля сжатия `compress.running` (ручное сжатие) — «Сжатие контекста…» в заголовке; пока стоит,
        автосжатие поверх не запускается; снята — заголовок обычный, порог работает (решение владельца 02.11)."""
        agent = self.quiet_agent()
        with as_module(COMPRESS):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'compress.running', True)
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: 'Compressing' in (self.caption(agent)[0][1] or ''), SECONDS))
        await self.ticks()
        self.assertFalse(any(self.cut(agent)), 'ленту уже жмут — второе сжатие не пускается')
        with as_module(COMPRESS):
            self.acts.kernel_get_activity_atomic(agent).meta.try_delete(AREA_GLOBAL, 'compress.running')
        self.assertTrue(await self.wait_for(lambda: 'Compressing' not in (self.caption(agent)[0][1] or 'x'), SECONDS))
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), 'метки нет — порог работает')

    async def test_service_rooms_get_no_caption(self):
        ctx = self.code('state').CTX
        service = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                      ((AREA_GLOBAL, 'service_room', True),))
        root = self.acts.kernel_get_activity_info_atomic(service).root_activity_id
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(root).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        self.fill(root, 2, 'short')
        await self.ticks()
        self.assertFalse(self.caption(root)[0][0])


class ServiceRoomTest(AutocompressCase):
    async def test_service_rooms_and_their_nests_are_never_compressed(self):
        ctx = self.code('state').CTX
        service = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                      ((AREA_GLOBAL, 'service_room', True),))
        root = self.acts.kernel_get_activity_info_atomic(service).root_activity_id
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(root).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        inner = self.quiet_agent(service)
        nested = self.code('state').CTX.kernel_create_agent_room_atomic(inner, AgentActivityParams())
        nested_root = self.acts.kernel_get_activity_info_atomic(nested).root_activity_id
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(nested_root).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        for agent in (root, inner, nested_root):
            self.fill(agent, 10)
        await self.ticks(4)
        for agent in (root, inner, nested_root):
            self.assertFalse(any(self.cut(agent)), agent)
            self.assertTrue(self.record(agent).service, agent)


class HysteresisTest(AutocompressCase):
    SETTINGS = {'policy_name = ""': 'policy_name = "stand_fail"', 'cooldown_seconds = 60': 'cooldown_seconds = 2'}

    async def test_failed_compression_is_not_repeated_until_feed_moves_and_cooldown_passes(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: 'autocompress.compress_failed' in self.codes(), SECONDS))
        await self.ticks(4)
        self.assertEqual(self.codes().count('autocompress.compress_failed'), 1, 'лента не менялась — не молотим')
        self.add(agent, 'more')
        self.assertTrue(await self.wait_for(lambda: self.codes().count('autocompress.compress_failed') == 2, SECONDS))


class WaitToolsTest(AutocompressCase):
    SETTINGS = {'wait_timeout = 30': 'wait_timeout = 30'}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gate = AsyncManualResetEvent('stand.gate')
        gate = self.gate

        async def slow(**kwargs):
            while not await gate.try_wait_for(0.05):
                pass
            return 'done'
        self.register_tool('slow', slow)

    async def test_compression_waits_for_the_agents_own_tool(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        self.launch(agent, 'slow')
        await self.ticks(3)
        self.assertFalse(any(self.cut(agent)), 'тул агента работает — ждём')
        self.gate.set()
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))

    async def test_old_wait_does_not_hold_replacement_with_the_same_id(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        frame = self.snapshot_i(self.kernel)
        self.addCleanup(frame.release)
        previous = self.acts.kernel_get_activity_atomic(agent)
        self.launch(agent, 'slow')
        running = self.code('state').RUNNING
        self.assertTrue(await self.wait_for(lambda: running.contains(previous), SECONDS))
        self.assertFalse(any(self.cut(agent)))
        await self.load_world(self.kernel, frame)
        self.assertIsNot(self.acts.kernel_get_activity_atomic(agent), previous)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assertTrue(await self.wait_for(lambda: not running.contains(previous), SECONDS))

class WaitTimeoutTest(AutocompressCase):
    async def test_compression_goes_on_after_the_wait_timeout(self):
        gate = AsyncManualResetEvent('stand.gate.timeout')

        async def slow(**kwargs):
            while not await gate.try_wait_for(0.05):
                pass
            return 'done'
        self.register_tool('slow', slow)
        agent = self.quiet_agent()
        self.fill(agent, 10)
        tool = self.launch(agent, 'slow')
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(tool), 'жали при живом туле')
        gate.set()

    async def test_grandchildren_are_not_waited_for(self):
        gate = AsyncManualResetEvent('stand.gate.grand')

        async def slow(**kwargs):
            while not await gate.try_wait_for(0.05):
                pass
            return 'done'
        self.register_tool('slow', slow)
        agent = self.quiet_agent()
        middle = self.launch(agent, 'slow')
        self.launch(middle, 'slow')
        self.assertEqual(self.code('trigger')._busy(self.code('state').CTX, agent), True)
        gate.set()
        self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(middle), SECONDS))


class NoRoomWaitTest(AutocompressCase):
    SETTINGS = {'wait_timeout = 30': 'wait_timeout = 30', 'wait_rooms = true': 'wait_rooms = false'}

    async def test_rooms_are_not_waited_for_when_switched_off(self):
        agent = self.quiet_agent()
        room = self.code('state').CTX.kernel_create_agent_room_atomic(agent, AgentActivityParams())
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(room))


class PauseTest(AutocompressCase):
    async def test_no_passes_while_the_world_is_paused(self):
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            agent = self.quiet_agent()
            self.fill(agent, 10)
            await self.ticks(4)
            self.assertIsNone(self.record(agent), 'на паузе тикер стоит')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))


class IndirectAgentsTest(AutocompressCase):
    async def test_agent_born_by_a_dead_tool_is_monitored(self):
        async def spawn(**kwargs):
            ctx = self.code('state').CTX
            return ctx.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams()).value
        self.register_tool('spawn', spawn)
        holder = self.quiet_agent()
        born = []
        self.subscribe(self.kernel, 'after_kernel_create_agent_activity_atomic',
                       lambda payload: born.append(payload.activity_id), module='born')
        tool = self.launch(holder, 'spawn')
        self.assertTrue(await self.wait_for(lambda: born and not self.acts.kernel_activity_exists_atomic(tool),
                                            SECONDS))
        agent = born[-1]
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))

    async def test_agent_in_a_parallel_root_room_is_monitored(self):
        ctx = self.code('state').CTX
        room = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams())
        root = self.acts.kernel_get_activity_info_atomic(room).root_activity_id
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(root).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        self.fill(root, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(root)), SECONDS), self.dump(root))

    async def test_dead_agents_leave_the_list(self):
        agent = self.quiet_agent()
        self.assertTrue(self.code('state').AGENTS.contains(agent.value))
        with as_module(TESTER):
            self.acts.kernel_delete_activity_atomic(agent)
        self.assertTrue(await self.wait_for(lambda: not self.code('state').AGENTS.contains(agent.value), SECONDS))


class SnapshotTest(AutocompressCase):
    def running(self, agent):
        return self.acts.kernel_get_activity_atomic(agent).meta.try_get(AREA_GLOBAL, 'compress.running')[0]

    def mark_running(self, agent):
        with as_module(COMPRESS):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'compress.running', True)

    async def test_stale_mark_from_p_reschedules_without_a_new_message(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        capture = self.context(self.kernel)
        self.addCleanup(self.release, self.kernel, capture)
        first = capture.capture_frame()
        self.addCleanup(first.release)
        self.mark_running(agent)
        tail = capture.try_capture_p_frame()
        self.addCleanup(tail.release)
        await self.load_world(self.kernel, first, (tail,), params=LoadParams(module_state='skip'))
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assertTrue(await self.wait_for(lambda: not self.running(agent), SECONDS))

    async def test_stale_mark_from_i_clears_below_threshold_on_resume(self):
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            agent = self.quiet_agent()
            self.fill(agent, 2, 'short')
            self.mark_running(agent)
            frame = self.snapshot_i(self.kernel)
            self.addCleanup(frame.release)
            await self.load_world(self.kernel, frame)
            self.assertIsNone(self.record(agent))
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: self.record(agent) is not None, SECONDS))
        self.assertFalse(self.running(agent))
        self.assertFalse(self.record(agent).running)
        self.assertFalse(any(self.cut(agent)))

    async def test_two_loads_before_reconciliation_only_restart_current_feed(self):
        agent = self.quiet_agent()
        self.fill(agent, 10)
        self.mark_running(agent)
        frame = self.snapshot_i(self.kernel)
        self.addCleanup(frame.release)
        first = await self.materialize(self.kernel, frame)
        second = await self.materialize(self.kernel, frame)
        self.set_snapshot(self.kernel, first)
        earlier = self.acts.kernel_get_activity_atomic(agent)
        self.set_snapshot(self.kernel, second)
        current = self.acts.kernel_get_activity_atomic(agent)
        self.assertIsNot(current, earlier)
        state = self.code('state')
        self.code('monitor')._check(state.CTX, agent.value, earlier)
        self.assertIs(state.AGENTS.try_get(agent.value)[1], current)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))
        self.assertIs(earlier.meta.try_get(AREA_GLOBAL, 'compress.running')[1], True)
        self.assertTrue(await self.wait_for(lambda: not self.running(agent), SECONDS))

    async def test_agent_from_a_snapshot_is_monitored(self):
        agent = self.quiet_agent()
        self.fill(agent, 2, 'short')
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(agent))
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: any(self.cut(agent)), SECONDS), self.dump(agent))

    def test_state_functions_are_empty(self):
        main = self.code('main')
        ctx = self.code('state').CTX
        self.assertIsNone(main.get_i_state(ctx, None, lambda: ()))
        self.assertIsNone(main.get_p_state(ctx, None, lambda: (), None, ()))


class WindowShareTest(AutocompressCase):
    """Цель политики долей окна (решение архитектора 29.10): у ленты агента — от окна его модели (инференс; окно дамми —
    записью оператора, 8192), без ответа инференса — от условного окна модуля сжатия (128000). Неизвестный провайдер
    окно не отнимает: инференс подбирает агенту запасного."""
    SETTINGS_TAIL = KNOWN_WINDOW
    POLICY = {'meta': {'name': 'share'}, 'targets': [{
        'meta': {'name': 'tokens'}, 'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'},
        'target_value': {'of_context_window': 0.1}}], 'phases': [{'max_iterations': 1, 'actions': []}]}

    async def compress(self, agent):
        feed = importlib.import_module(f'modules.{COMPRESS}.feed')
        with as_module(COMPRESS):
            return await feed.compress_feed(agent, policy=self.POLICY)

    async def test_share_is_taken_from_the_agents_model_window(self):
        agent = self.quiet_agent()
        self.fill(agent, 1, 'short')
        report = await self.compress(agent)
        self.assertEqual(report['metrics_before'][0][2], 819, '0.1 от 8192')

    async def test_share_falls_back_to_the_default_window(self):
        """Лента не агента (комната): инференс окна не называет."""
        self.add(self.room_id, 'short')
        report = await self.compress(self.room_id)
        self.assertEqual(report['metrics_before'][0][2], 12800, '0.1 от 128000')


class NoCompressModuleTest(AutocompressCase):
    ALONE = True

    async def test_without_compression_module_feeds_are_measured_but_not_compressed(self):
        self.assertIn('autocompress.no_compress_module', self.codes())
        agent = self.quiet_agent()
        self.fill(agent, 10)
        self.assertTrue(await self.wait_for(lambda: self.record(agent) is not None
                                            and self.record(agent).held, SECONDS))
        await self.ticks()
        self.assertFalse(any(self.cut(agent)))
        meta = self.acts.kernel_get_activity_atomic(agent).meta
        found, text = meta.try_get(AREA_GLOBAL, 'gui.caption_override')
        self.assertTrue(found and text.startswith('{{original}} ') and '/' not in text, text)
        self.assertFalse(meta.try_get(AREA_GLOBAL, 'gui.caption_progress')[0], 'окна нет — полосы нет')
        self.assert_no_warnings(self.kernel, allowed=('autocompress.no_compress_module',))


class UnloadTest(AutocompressCase):
    async def test_unload_leaves_no_registrations(self):
        agent = self.quiet_agent()
        self.fill(agent, 2, 'short')
        await self.ticks(2)
        await self.kernel.kernel_shutdown_async(0)
        self.assertNotIn('modules.registration_auto_removed', self.codes())
        self.assertNotIn('modules.task_failed', self.codes())


if __name__ == '__main__':
    unittest.main()
