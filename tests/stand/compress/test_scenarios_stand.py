# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарии стоковой политики на настоящем модуле изображений (проверка архитектора 28.10): только текст, только
картинки, текст и картинки, краевые случаи (пусто, одно пустое сообщение, один короткий текст, одна картинка). Цель
стоковой политики — токены любого чанка дверью ядра (≤ 20 000); тактика картинок — дополнение `.compress` модуля
изображений. Каждый сценарий — с «LLM» (тестовый `converter_any_llm`) и без неё (LLM-действия пропускаются, текст
режут алгоритмы фазы 3)."""
import importlib

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from tests._support.frames import as_module
from tests._support.waiting import within
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, code

TARGET = 20000                       # цель стоковой политики, токенов
WORDS = 'слово '                     # ≈1,35 токена на слово по линейке текста ядра


class ScenarioCase(CompressStandCase):
    LLM = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self._shutdown_pool)
        self.lib = importlib.import_module('modules.images.lib.microimg')
        samples.CALLS.clear()
        if self.LLM:
            with as_module('tester'):
                self.kernel.multimodal.kernel_register_effector_atomic(samples.llm())

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    def png(self, width, height, shade=0):
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((shade % 256, 80, 160, 255)) * (width * height))
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            self.lib.encode_png(frame), type_hint='image/png', extension='png')

    def tokens(self, messages):
        return sum(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(chunk)
                   for message in messages for chunk in message.chunks_non_atomic())

    @staticmethod
    def images(messages):
        return [chunk for message in messages for chunk in message.chunks_non_atomic() if not hasattr(chunk, 'text')]

    async def compress(self, messages):
        out, report = await code('public.api').compress_messages(messages, None)
        self.assertTrue(report['success'], report)
        self.assertEqual(report['effector_errors'], [])
        self.assertLessEqual(self.tokens(out), TARGET)
        return out, report

    def assert_quiet(self):
        """Без LLM — только ожидаемое «нет converter_any_llm»; иначе тишина."""
        allowed = set() if self.LLM else {'compress.missing_entity'}
        codes = {notice.code for notice in self.kernel.notifications.ring_snapshot()
                 if notice.severity in ('WARNING', 'ERROR', 'CRITICAL')}
        self.assertLessEqual(codes, allowed)


class EdgeTest(ScenarioCase):
    async def test_nothing_to_do_is_left_untouched(self):
        for messages in ((), (Message(()),), (Message((TextChunk('привет'),)),), (Message((self.png(800, 600),)),)):
            with self.subTest(messages=len(messages)):
                out, report = await self.compress(messages)
                self.assertEqual(report['phases'], [], 'цель достигнута сразу — фазы не идут')
                self.assertEqual([m.chunks_non_atomic() for m in out], [m.chunks_non_atomic() for m in messages])
        self.assert_quiet()


class TextOnlyTest(ScenarioCase):
    async def test_one_big_text(self):
        out, _report = await self.compress((Message((TextChunk(WORDS * 30000),)),))
        self.assertEqual(len(out), 1)
        self.assert_quiet()

    async def test_many_short_texts(self):
        """Много реплик короче порога обрезки: без LLM их склеивает фаза 3 и режет середину."""
        messages = tuple(Message((TextChunk(WORDS * 300),)) for _ in range(150))
        out, _report = await self.compress(messages)
        self.assertLess(len(out), len(messages))
        self.assert_quiet()


class ImagesOnlyTest(ScenarioCase):
    async def test_images_over_the_target_shrink(self):
        messages = tuple(Message((self.png(800, 600, shade),)) for shade in range(40))
        self.assertGreater(self.tokens(messages), TARGET)
        out, _report = await self.compress(messages)
        self.assertEqual(len(self.images(out)), 40, 'фазы 1 хватает: каждая уменьшена, слияния нет')
        self.assert_quiet()


class MixedTest(ScenarioCase):
    async def test_text_and_images(self):
        messages = tuple(Message((TextChunk(WORDS * 3000), self.png(800, 600, shade))) for shade in range(12))
        out, _report = await self.compress(messages)
        if not self.LLM:
            self.assertEqual(len(self.images(out)), 1, 'без LLM картинки слиты в один коллаж')
        self.assert_quiet()


class EdgeWithLlmTest(EdgeTest):
    LLM = True


class TextOnlyWithLlmTest(TextOnlyTest):
    LLM = True


class ImagesOnlyWithLlmTest(ImagesOnlyTest):
    LLM = True


class MixedWithLlmTest(MixedTest):
    LLM = True
