# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Арх 043 §7а; концепт 043 «Конвенция наличия простых анализаторов» (канон v26.74, решение владельца 23.10):
распознавание типа бинарного чанка ручкой менеджера — анализаторы `analyzer_*_is_content` отвечают типом или отказом
(четыре равноправные формы), формат бьёт своё семейство, спор форматов решает расширение, иначе — честная
неоднозначность; мусорный ответ — отказ с оповещением, исключение — отказ и доклад `effector_error` владельцу;
неатомарная форма слышит только синхронных; кеш чанка по поколению реестра и расширению; текстовый — не распознан."""
from kernel.errors import ErrorKind
from kernel.events import FORM_SYNC
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession,
                               ContentTypeDetection, SingleShotSession)
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module

CALLS = []


def answering(answer):
    """Класс синхронного тела анализатора, который всегда отвечает `answer` и отмечает вызов."""
    class Answer(SingleShotSession):
        def process(self, input, parameters):
            CALLS.append(answer)
            return answer
    return Answer


class AsyncZip(AsyncSingleShotSession):
    async def process(self, input, parameters):
        CALLS.append('async')
        return {'value': 'application/zip', 'extensions': ['zip']}


class Broken(SingleShotSession):
    def process(self, input, parameters):
        raise ValueError('анализатор сломан: 0x7c8')


class ContentTypeDetectionTest(MultimodalAsyncCase):
    def setUp(self):
        super().setUp()
        CALLS.clear()

    def make_kernel(self, **overrides):
        kernel = super().make_kernel(**overrides)
        self.reports = []
        with as_module('error_watch'):
            for event in ('error_reported_atomic', 'error_reported_non_atomic'):
                kernel.events.kernel_subscribe_atomic(event, lambda payload: self.reports.append(payload.report),
                                                      FORM_SYNC, 0)
        return kernel

    def recognizer(self, kernel, name, session, module='content', **kwargs):
        kwargs.setdefault('universality', UNIVERSAL_BINARY)
        return self.register(kernel, Analyzer(name=name, session=session, execution=EXECUTION_IN_PROCESS_ONLY,
                                              max_duration=9.05, **kwargs), module)

    def png(self, kernel):
        return self.hot_chunk(kernel, b'\x89PNG\r\n\x1a\n' + b'\x00' * 16)

    @staticmethod
    def detect(kernel, chunk, extension=None):
        return kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic(chunk, extension)

    async def test_format_beats_its_family(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_image_is_content', answering({'value': 'image'}))
        self.recognizer(kernel, 'analyzer_image_png_is_content',
                        answering({'value': 'IMAGE/PNG', 'extensions': ['.PNG']}))
        result = self.detect(kernel, self.png(kernel))
        self.assertIsInstance(result, ContentTypeDetection)
        self.assertEqual(result.content_type, 'image/png', 'подсказка — без учёта регистра')
        self.assertFalse(result.ambiguous)
        self.assertEqual({(c.content_type, c.extensions, c.analyzer) for c in result.candidates},
                         {('image', (), 'analyzer_image_is_content'),
                          ('image/png', ('png',), 'analyzer_image_png_is_content')})

    async def test_nothing_answered_is_not_ambiguous(self):
        kernel = self.make_kernel()
        self.assertEqual(self.detect(kernel, self.png(kernel)), ContentTypeDetection(None, (), False))
        self.recognizer(kernel, 'analyzer_image_is_content', answering(None))
        self.assertEqual(self.detect(kernel, self.png(kernel)), ContentTypeDetection(None, (), False))

    async def test_four_forms_of_refusal_are_equal(self):
        kernel = self.make_kernel()
        for index, refusal in enumerate((False, None, {'value': False}, {'value': None})):
            self.recognizer(kernel, f'analyzer_r{index}_is_content', answering(refusal))
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        result = await kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(self.png(kernel))
        self.assertEqual(result.content_type, 'image/png')
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(len(CALLS), 5, 'опрошены все')
        self.assertEqual(self.reports, [], 'отказ — не ошибка')
        self.assertFalse([n for n in kernel.notifications.ring_snapshot()
                          if n.code == 'multimodal.content_type_bad_answer'])

    async def test_garbage_answer_is_a_refusal_with_a_notification(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_odd_is_content', answering({'value': True}))
        self.recognizer(kernel, 'analyzer_ext_is_content', answering({'value': 'image/gif', 'extensions': 'gif'}))
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        result = self.detect(kernel, self.png(kernel))
        self.assertEqual(result.content_type, 'image/png')
        notes = [n for n in kernel.notifications.ring_snapshot() if n.code == 'multimodal.content_type_bad_answer']
        self.assertEqual(len(notes), 2)
        self.assertTrue(any('analyzer_odd_is_content' in str(n.payload) for n in notes))

    async def test_exception_is_a_refusal_reported_once_to_the_owner(self):
        kernel = self.make_kernel(strict_errors=False)
        self.recognizer(kernel, 'analyzer_broken_is_content', Broken, module='brokenmod')
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        for form in ('non_atomic', 'async'):
            with self.subTest(form=form):
                self.reports.clear()
                chunk = self.png(kernel)
                if form == 'async':
                    result = await kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(chunk)
                else:
                    result = self.detect(kernel, chunk)
                self.assertEqual(result.content_type, 'image/png', 'остальные опрошены')
                found = [r for r in self.reports if r.kind == ErrorKind.EFFECTOR_ERROR]
                self.assertEqual(len(found), 1, 'тело доложено один раз — исполнителем, без повтора')
                self.assertEqual(found[0].culprit, 'brokenmod')
                self.assertIn('analyzer_broken_is_content', found[0].where)

    async def test_strict_funnel_gives_the_exception_to_the_caller(self):
        kernel = self.make_kernel(strict_errors=True)
        self.recognizer(kernel, 'analyzer_broken_is_content', Broken)
        with self.assertRaises(ValueError):
            self.detect(kernel, self.png(kernel))

    async def test_extension_settles_a_dispute_of_formats(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_archive_zip_is_content',
                        answering({'value': 'application/zip', 'extensions': ['zip', 'jar']}))
        self.recognizer(kernel, 'analyzer_document_docx_is_content', answering(
            {'value': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
             'extensions': ['docx']}))
        chunk = self.hot_chunk(kernel, b'PK\x03\x04' + b'\x00' * 26)
        undecided = self.detect(kernel, chunk)
        self.assertTrue(undecided.ambiguous)
        self.assertIsNone(undecided.content_type)
        self.assertEqual(len(undecided.candidates), 2)
        self.assertEqual(self.detect(kernel, chunk, '.DOCX').content_type,
                         'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
        self.assertEqual(self.detect(kernel, chunk, 'jar').content_type, 'application/zip')
        self.assertTrue(self.detect(kernel, chunk, 'png').ambiguous, 'расширения нет ни у кого — неоднозначно')

    async def test_two_families_without_formats_are_ambiguous(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_archive_is_content', answering({'value': 'archive'}))
        self.recognizer(kernel, 'analyzer_document_is_content', answering({'value': 'document'}))
        result = self.detect(kernel, self.png(kernel))
        self.assertTrue(result.ambiguous)

    async def test_same_hint_from_two_analyzers_is_one_answer(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_image_is_content', answering({'value': 'image/png'}))
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        result = self.detect(kernel, self.png(kernel))
        self.assertEqual((result.content_type, result.ambiguous, len(result.candidates)), ('image/png', False, 2))

    async def test_text_chunk_is_not_recognized(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_any_is_content', answering({'value': 'text/x-anything'}),
                        universality='universal_binary_and_text')
        text = self.text('{"a": 1}', hint='application/json')
        self.assertEqual(self.detect(kernel, text), ContentTypeDetection(None, (), False))
        self.assertEqual(await kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(text),
                         ContentTypeDetection(None, (), False))
        self.assertEqual(CALLS, [])

    async def test_non_atomic_form_hears_only_synchronous(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_archive_zip_is_content', AsyncZip)
        chunk = self.hot_chunk(kernel, b'PK\x03\x04')
        self.assertIsNone(self.detect(kernel, chunk).content_type)
        self.assertEqual(CALLS, [])
        result = await kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(chunk)
        self.assertEqual(result.content_type, 'application/zip', 'неполный итог неатомарной формы асинхронной не отдан')
        self.assertEqual(self.detect(kernel, chunk).content_type, 'application/zip', 'полный итог годится и ей')

    async def test_cache_by_generation_and_extension(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        chunk = self.png(kernel)
        self.detect(kernel, chunk)
        self.detect(kernel, chunk)
        self.assertEqual(len(CALLS), 1, 'второй раз — из кеша чанка')
        self.detect(kernel, chunk, 'png')
        self.assertEqual(len(CALLS), 2, 'другое расширение — другой ключ')
        self.recognizer(kernel, 'analyzer_image_is_content', answering({'value': 'image'}))
        self.assertEqual(len(self.detect(kernel, chunk).candidates), 2, 'новое поколение реестра — кеш чужой')
        with as_module('content'):
            kernel.multimodal.kernel_delete_effector_atomic('analyzer_image_png_is_content')
        self.assertEqual(self.detect(kernel, chunk).content_type, 'image', 'снятый анализатор больше не отвечает')

    async def test_only_recognizers_that_accept_the_chunk(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_raw_is_content', answering({'value': 'test/raw'}),
                        universality='not_universal', input_types=('test/packed',))
        self.recognizer(kernel, 'analyzer_size_of_content', answering({'value': 'test/other'}))
        self.assertIsNone(self.detect(kernel, self.png(kernel)).content_type, 'не принимает / не по маске')
        packed = self.hot_chunk(kernel, b'xx', type_hint='test/packed')
        self.assertEqual(self.detect(kernel, packed).content_type, 'test/raw')
        self.assertEqual(len(CALLS), 1)

    async def test_module_context_doors(self):
        kernel = self.make_kernel()
        self.recognizer(kernel, 'analyzer_image_png_is_content', answering({'value': 'image/png'}))
        from kernel.modules.context import ModuleContext
        for name in ('kernel_detect_content_type_or_ambiguity_non_atomic',
                     'kernel_detect_content_type_or_ambiguity_async'):
            self.assertTrue(hasattr(ModuleContext, name), name)
