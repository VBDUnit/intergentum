# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Политика конвертации на стенде (ТЗ 2.2г; арх инференса §7.3, §7.4, §13, §14а): уровни (провайдер → глобальная →
дополнения `.inference_politics/` → стоковый финал), действия, рекурсивный прогон и его потолок, подстановка пределов
модели, тип по байтам, нативная картинка в запросе и ascii-набросок для слепой модели, `open_attachment` по байтам.

Набор стенда — копии модулей inference и images (эффекторы картинок, пул воркеров настоящий) и пробного модуля
`politics_probe` (только папка `.inference_politics`, её файлы стенд пишет перед каждым ядром). Политика картинок — файл
самого модуля (арх images §6, цепочка правил v26.150).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import base64
import importlib
import json
import os
import shutil
import struct
import tempfile
from unittest import mock

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.stand.inference import _support
from tests.stand.inference._support import InferenceStandCase, MODULE, settings_text

PROBE = 'politics_probe'
IMAGES = 'images'
FOLDER = '.inference_politics'
PROBE_SOURCE = os.path.join(ROOT, 'tests', '_dummies', 'inference', PROBE)
#: Правила модуля изображений — его собственный файл (канон v26.150, арх images §6): копия-предложение в фикстурах
#: снята, когда модуль принял формат и цепочку правил.
IMAGES_POLICY = os.path.join(ROOT, 'modules', 'images', '.inference_politics', 'images.toml')
SEEING = '[models."dummy-model"]\nmodalities = ["text", "image"]\n'
#: Начало подписи о конвертации (`[render].converted_note`, ТЗ 2.2д §3).
CONVERTED = 'this content was converted from its original format'
_SET = []


def politics_set():
    """Набор стенда: копии inference, images и пробного модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-inference-politics-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name, source in ((MODULE, _support.SOURCE_DIR), (IMAGES, os.path.join(ROOT, 'modules', IMAGES)),
                             (PROBE, PROBE_SOURCE)):
            shutil.copytree(source, os.path.join(folder, name), ignore=ignore)
        shutil.copyfile(IMAGES_POLICY, os.path.join(folder, IMAGES, FOLDER, 'images.toml'))
        _SET.append(folder)
    return _SET[0]


def type_is(*types):
    return {'assert': 'dict.value_asserts', 'key': 'type', 'inner': {'assert': 'str.value_in', 'values': list(types)}}


def rule(when, action):
    """Правило `[[conversion]]` строкой TOML."""
    lines = ['[[conversion]]']
    if when is not None:
        lines.append(f'when = {_support.toml_value(when)}')
    lines.append(f'action = {_support.toml_value(action)}')
    return '\n'.join(lines) + '\n'


def bmp_bytes(width=8, height=6, bgr=(10, 20, 200)):
    """Простой BMP 24 бита (кодера bmp у модуля картинок нет — файл собирается по спецификации формата)."""
    row = bytes(bgr) * width
    row += bytes((4 - len(row) % 4) % 4)
    pixels = row * height
    header = struct.pack('<2sIHHI', b'BM', 54 + len(pixels), 0, 0, 54)
    info = struct.pack('<IiiHHIIiiII', 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    return header + info + pixels


def png_size(data):
    """Ширина и высота из заголовка IHDR png."""
    return struct.unpack('>II', bytes(data[16:24]))


class PoliticsStandCase(InferenceStandCase):
    #: Файлы дополнений пробного модуля: имя → текст.
    ADDITIONS = {}
    SETTINGS_TAIL = ''

    async def asyncSetUp(self):
        folder = os.path.join(politics_set(), PROBE, FOLDER)
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        for name, text in self.ADDITIONS.items():
            with open(os.path.join(folder, name), 'w', encoding='utf-8') as stream:
                stream.write(text)
        await super().asyncSetUp()
        self.lib = importlib.import_module(f'modules.{IMAGES}.lib.microimg')

    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, politics_set(), {MODULE: {'critical': True}, IMAGES: {'critical': True},
                                                   PROBE: {'critical': True}})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(os.path.join(politics_set(), MODULE, 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    # --- картинки ---

    def png_bytes(self, width=8, height=6, color=(200, 20, 10, 255)):
        r, g, b, a = color
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((b, g, r, a)) * (width * height))
        return self.lib.encode_png(frame)

    def binary(self, data, hint, extension='bin'):
        return self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint, extension=extension)

    async def raw_chunk(self, width=16, height=8):
        """Сырая картинка (`image/bgra8`) — результат настоящего декодера модуля картинок."""
        png = self.binary(self.png_bytes(width, height), 'image/png', 'png')
        chain = self.kernel.multimodal.kernel_build_chain_atomic(['decoder_image_png'])
        return await chain.run_async(png)

    async def ask(self, *chunks):
        """Агент, реплика собеседника с чанками → запрос провайдеру."""
        agent = self.agent()
        self.add(agent, chunks=(TextChunk('look at'),) + chunks)
        await self.settle(agent, seconds=30.0)
        return self.request()['messages'][-1]['content']

    @staticmethod
    def parts(content, kind):
        return [part for part in content if part['type'] == kind] if isinstance(content, list) else []

    @staticmethod
    def text(content):
        if isinstance(content, str):
            return content
        return '\n'.join(part['text'] for part in content if part['type'] == 'text')

    def assert_preview_text(self, chunk, content):
        self.assertIsInstance(content, str)
        label = chunk.attachment_reference
        self.assertIn(label, content.splitlines())
        self.assertGreater(len(content.partition(label + '\n')[2].strip()), 8, content)

    def loud(self, code):
        return [n.payload for n in self.notifications(self.kernel, code=code)]


class SeeingModelTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING

    async def test_png_goes_natively(self):
        data = self.png_bytes()
        chunk = self.binary(data, 'image/png', 'png')
        content = await self.ask(chunk)
        images = self.parts(content, 'image')
        self.assertEqual(len(images), 1, f'картинка — частью сообщения: {content!r}')
        self.assertEqual(images[0]['media_type'], 'image/png')
        self.assertEqual(bytes(images[0]['data']), data, 'в пределах — тот же чанк, байт в байт')
        self.assertEqual(images[0]['name'], chunk.visible_name)
        self.assertIn('look at', self.text(content))
        self.assertNotIn(CONVERTED, self.text(content), 'тип не менялся — подписи нет')

    async def test_each_attachment_has_its_own_reference(self):
        """Арх инференса §7.4 (инвариант для всех семейств): бинарный чанк в тексте — полная ссылка на том месте, где
        он стоит в сообщении; само вложение едет следом. Имя ставит общая сборка, а не адаптер провайдера."""
        first, second = self.png_bytes(), self.png_bytes(color=(9, 5, 19, 255))
        a = self.binary(first, 'image/png', 'png')
        b = self.binary(second, 'image/png', 'png')
        content = await self.ask(a, b)
        kinds = [(part['type'], part.get('text', '').splitlines()[-1] if part['type'] == 'text' else None)
                 for part in content]
        self.assertEqual(kinds, [('text', a.attachment_reference), ('image', None), ('text', b.attachment_reference), ('image', None)],
                         repr(content))
        self.assertIn('look at', content[0]['text'], 'текст до вложения — на своём месте')

    async def test_lying_hint_is_overruled_by_bytes(self):
        content = await self.ask(self.binary(self.png_bytes(), 'application/octet-stream'))
        images = self.parts(content, 'image')
        self.assertEqual([part['media_type'] for part in images], ['image/png'], repr(content))

    async def test_named_text_and_binary_keep_their_references_in_order(self):
        plan = TextChunk('agenda', id_tail='План')
        image = self.binary(self.png_bytes(), 'image/png', 'png')
        content = await self.ask(plan, image, plan)
        self.assertEqual(self.text(content).splitlines(),
                         ['look at', plan.attachment_reference, 'agenda', image.attachment_reference,
                          plan.attachment_reference, 'agenda'])

    async def test_text_only_request_keeps_string_content(self):
        agent = self.agent()
        self.add(agent, 'plain words')
        await self.settle(agent)
        self.assertEqual(self.request()['messages'][-1]['content'], 'plain words', 'без вложений — строка, как было')


class ToolResultAttachmentsTest(PoliticsStandCase):
    """Вложения ответа тула (арх инференса §7.4; решение владельца 02.11, вариант (а)): имя бинарного чанка ставит общая
    сборка везде одинаково; куда физически едет само вложение — свойство протокола семейства. Семейство, чей протокол
    не несёт вложений в ответе тула (`tool_result_attachments = False`, как Chat Completions), получает ответ тула
    текстом с именами на местах, а вложения — следующей репликой пользователя, собранной тем же правилом «имя, затем
    вложение». Адаптер про имена не знает."""
    SETTINGS_TAIL = SEEING

    def _family(self):
        return importlib.import_module(f'modules.{MODULE}.providers.families.dummy').DummyFamily

    async def _request_with_tool_image(self, tool='draw'):
        self.register_tool('instant')
        author = self.launch(self.root, 'instant')
        agent = self.agent()
        with _support.as_module(_support.TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        self.add(agent, 'draw it')
        call = TextChunk(self.kernel.kernel_generate_tool_call_text_atomic(tool, {'what': 'chart'}))
        with _support.as_module('inference'):
            call.meta.set(AREA_SEMILOCAL, 'inference.field', 'tool_calls')
            call.meta.set(AREA_SEMILOCAL, 'inference.call_id', 'c1')
            call.meta.set(AREA_SEMILOCAL, 'inference.provider_stamp', 'dummy/dummy-model')
        self.add(agent, chunks=(call,), author=agent)
        image = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            self.png_bytes(), type_hint='image/png', extension='png',
            id_tail='diagram')
        self.put_slot(agent, author, tool=tool, call_id='c1', chunks=(TextChunk('done'), image))
        with _support.as_module(_support.TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.delete(AREA_GLOBAL, 'inference.disable')
        self.add(agent, 'thanks')
        await self.settle(agent, seconds=30.0)
        return self.request()['messages'], image

    async def test_without_attachments_in_tool_results_they_follow_as_a_user_reply(self):
        self.assertIs(self._family().tool_result_attachments, False, 'дамми повторяет протокол Chat Completions')
        messages, image = await self._request_with_tool_image()
        roles = [message['role'] for message in messages]
        tool = roles.index('tool')
        self.assertEqual(messages[tool]['content'], f'done\n{image.attachment_reference}', 'ответ тула — текст, имя на своём месте')
        follow = messages[tool + 1]
        self.assertEqual(follow['role'], 'user', repr(messages))
        self.assertEqual([part['type'] for part in follow['content'][:2]], ['text', 'image'], repr(follow))
        self.assertEqual(follow['content'][0]['text'], image.attachment_reference, 'вложение помечено тем же именем — общим правилом')
        self.assertEqual(follow['content'][1]['name'], image.visible_name)
        self.assertIn('thanks', self.text(messages[-1]['content']), 'реплика после — на месте')

    async def test_file_reader_shows_a_separate_filename_at_both_placements(self):
        messages, image = await self._request_with_tool_image('read_binary_file')
        tool = next(i for i, message in enumerate(messages) if message['role'] == 'tool')
        label = f'{image.attachment_reference}\nfilename: diagram.png'
        self.assertEqual(messages[tool]['content'], 'done\n' + label)
        parts = messages[tool + 1]['content']
        self.assertEqual(parts[0]['text'], label)
        self.assertEqual(parts[1]['name'], 'diagram.png')

    async def test_with_attachments_in_tool_results_they_stay_in_place(self):
        with mock.patch.object(self._family(), 'tool_result_attachments', True):
            messages, image = await self._request_with_tool_image()
        tool = next(message for message in messages if message['role'] == 'tool')
        self.assertEqual([part['type'] for part in tool['content']], ['text', 'image'], repr(tool))
        self.assertEqual(tool['content'][0]['text'], f'done\n{image.attachment_reference}')
        self.assertEqual(sum(1 for m in messages if m['role'] == 'user' and not isinstance(m['content'], str)), 0,
                         'переносить нечего')


class LiveSeeingModelTest(PoliticsStandCase):
    """Зрение — от поставщика (живой опрос, ТЗ 2.2д §2): записи оператора нет, поставщик сказал «видит» — картинка
    уходит нативно, а не ascii; окно — его же."""
    PROVIDER = 'models = ["*"]'
    EXTRA = {'models': [{'name': 'dummy-model', 'context_window': 19920, 'modalities': ['text', 'image']}]}

    async def test_png_goes_natively(self):
        data = self.png_bytes()
        content = await self.ask(self.binary(data, 'image/png', 'png'))
        images = self.parts(content, 'image')
        self.assertEqual([bytes(part['data']) for part in images], [data], repr(content))

    async def test_the_window_is_the_providers(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        with _support.as_module(_support.TESTER):
            window = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_context_window', agent)
        self.assertEqual(window, 19920)


class SeeingModelLimitsTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING + 'limits = { image = { max_side = 4 } }\n'

    async def test_image_is_fitted_to_the_model_limits(self):
        content = await self.ask(self.binary(self.png_bytes(16, 8), 'image/png', 'png'))
        images = self.parts(content, 'image')
        self.assertEqual(len(images), 1, repr(content)[:500])
        width, height = png_size(images[0]['data'])
        self.assertLessEqual(max(width, height), 4, 'предел модели приехал доводчику подстановкой')


class BlindModelTest(PoliticsStandCase):
    async def test_png_becomes_ascii_text(self):
        chunk = self.binary(self.png_bytes(), 'image/png', 'png')
        content = await self.ask(chunk)
        self.assertIsInstance(content, str, 'слепой модели — только текст')
        self.assert_preview_text(chunk, content)
        self.assertIn(CONVERTED + ' (image/png)', content, 'агент знает, что картинку подменили текстом')

    async def test_unknown_binary_is_a_stub(self):
        chunk = self.binary(b'PROBE ' + bytes((0xFF,)) * 34, 'application/x-probe', 'dat')
        content = await self.ask(chunk)
        self.assertIn(chunk.attachment_reference, content)


class ActionsTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    ADDITIONS = {
        'a_actions.toml': rule(type_is('application/x-stub'), 'stub') + rule(type_is('application/x-drop'), 'drop')
        + rule(type_is('application/x-text'), 'pass_through_as_text')
        + rule(type_is('application/x-missing'), {'kind': 'convert_direct', 'effector': 'processor_nothing_here'}),
    }

    async def test_stub_drop_and_text(self):
        stub = self.binary(b'stub bytes', 'application/x-stub')
        drop = self.binary(b'drop bytes', 'application/x-drop')
        text = self.binary('<svg>круг</svg>'.encode('utf-8'), 'application/x-text')
        content = await self.ask(stub, drop, text)
        self.assertNotIn(CONVERTED, content, 'заглушка, выброс и текст как есть — без подписи')
        self.assertIn(stub.attachment_reference, content)
        self.assertNotIn(drop.attachment_reference, content)
        self.assertNotIn('drop bytes', content)
        self.assertIn('<svg>круг</svg>', content)

    async def test_missing_effector_is_loud_and_falls_to_the_next_rule(self):
        chunk = self.binary(b'whatever', 'application/x-missing')
        content = await self.ask(chunk)
        self.assertIn(chunk.attachment_reference, content, 'дальше — стоковый финал: заглушка')
        self.assertTrue(self.loud('inference.policy_action_failed'))

    async def test_svg_of_the_images_addition_goes_as_text(self):
        content = await self.ask(self.binary(b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'image/svg+xml', 'svg'))
        self.assertIn('<svg xmlns', self.text(content))


class ErrorActionTest(PoliticsStandCase):
    ADDITIONS = {'err.toml': rule(type_is('application/x-error'), 'error')}

    async def test_error_does_not_start_the_generation(self):
        agent = self.agent()
        self.add(agent, chunks=(self.binary(b'x', 'application/x-error'),))
        await self.quiet(1.0)
        self.assertEqual(self.requests, [])
        self.assertTrue(self.loud('inference.policy_chunk_error'))


class RecursionTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    # png → jpeg пробным правилом (маршрутизатор: декодер → кодировщик jpeg); jpeg в пределах модели правила картинок
    # не берут — дальше стоковый финал, модель ест jpeg как есть
    ADDITIONS = {'a_jpeg.toml': rule(type_is('image/png'), {'kind': 'convert_auto', 'target': 'image/jpeg'})}

    async def test_the_result_is_run_through_the_policy_again(self):
        content = await self.ask(self.binary(self.png_bytes(), 'image/png', 'png'))
        self.assertEqual([part['media_type'] for part in self.parts(content, 'image')], ['image/jpeg'], repr(content))


class PassCapTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    ADDITIONS = {'a_loop.toml': rule(type_is('image/png'), {'kind': 'convert_auto', 'target': 'image/jpeg'})
                 + rule(type_is('image/jpeg'), {'kind': 'convert_auto', 'target': 'image/png'})}

    async def test_ping_pong_hits_the_cap(self):
        agent = self.agent()
        self.add(agent, chunks=(self.binary(self.png_bytes(), 'image/png', 'png'),))
        ok = await self.wait_for(lambda: self.loud('inference.policy_pass_cap'), 30.0)
        self.assertTrue(ok, 'потолок проходов — громко')
        payload = self.loud('inference.policy_pass_cap')[0]
        self.assertGreaterEqual(len(payload['rules']), 4, payload)
        self.assertEqual(self.requests, [], 'чанк → error: генерация не запущена')


class LevelsTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    OVERRIDES = {('multimodal.policy', 'conversion'): [{'when': type_is('application/x-a'), 'action': 'stub'}]}
    PROVIDER = 'multimodal = ' + _support.toml_value({'conversion': [{'when': type_is('application/x-b'),
                                                                      'action': 'drop'}]})
    ADDITIONS = {
        'b.toml': rule(type_is('application/x-a', 'application/x-b'), 'pass_through_as_text'),
        'c_broken.toml': '[[conversion]]\nwhen = { assert = "no.such_assertion" }\naction = "stub"\n',
        'd_bad_action.toml': '[[conversion]]\naction = "explode"\n',
    }

    async def test_operator_beats_the_addition_and_the_provider_beats_global(self):
        a = self.binary(b'alpha', 'application/x-a')
        b = self.binary(b'bravo', 'application/x-b')
        content = await self.ask(a, b)
        self.assertIn(a.attachment_reference, content, 'глобальная политика оператора перебила дополнение')
        self.assertNotIn('alpha', content)
        self.assertNotIn(b.attachment_reference, content, 'политика провайдера раньше глобальной')
        self.assertNotIn('bravo', content)

    async def test_a_broken_addition_is_loud_and_skipped(self):
        await self.ask(self.binary(self.png_bytes(), 'image/png', 'png'))
        paths = sorted(os.path.basename(payload['path']) for payload in self.loud('inference.politics_addition_invalid'))
        self.assertEqual(paths, ['c_broken.toml', 'd_bad_action.toml'])


class NotExtensibleTest(PoliticsStandCase):
    """Без единого правила модулей: стоковый финал — маршрутизатор в ближайший тип, который модель ест (арх §7.3)."""
    SETTINGS_TAIL = SEEING
    OVERRIDES = {('multimodal.policy', 'extensible'): False}

    async def test_seeing_model_gets_the_picture_by_itself(self):
        data = self.png_bytes()
        content = await self.ask(self.binary(data, 'image/png', 'png'))
        images = self.parts(content, 'image')
        self.assertEqual([bytes(part['data']) for part in images], [data], 'картинка — картинкой, без правил модулей')


class NotExtensibleBlindTest(PoliticsStandCase):
    OVERRIDES = {('multimodal.policy', 'extensible'): False}

    async def test_blind_model_gets_ascii_by_itself(self):
        chunk = self.binary(self.png_bytes(), 'image/png', 'png')
        content = await self.ask(chunk)
        self.assertIsInstance(content, str)
        self.assert_preview_text(chunk, content)

    async def test_bmp_without_rules_is_routed_too(self):
        chunk = self.binary(bmp_bytes(), 'image/bmp', 'bmp')
        content = await self.ask(chunk)
        self.assert_preview_text(chunk, content)


class NotExtensibleRawTest(PoliticsStandCase):
    OVERRIDES = {('multimodal.policy', 'extensible'): False}

    async def test_raw_goes_to_ascii_for_a_blind_model(self):
        raw = await self.raw_chunk()
        self.assertTrue(raw.type_hint.startswith('image/bgra'), raw.type_hint)
        content = await self.ask(raw)
        self.assertIsInstance(content, str)
        self.assert_preview_text(raw, content)


class NotExtensibleSeeingRawTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    OVERRIDES = {('multimodal.policy', 'extensible'): False}

    async def test_raw_is_encoded_for_a_seeing_model(self):
        content = await self.ask(await self.raw_chunk())
        images = self.parts(content, 'image')
        self.assertEqual(len(images), 1, repr(content)[:300])
        self.assertEqual(images[0]['media_type'], 'image/png', 'без потерь дешевле, чем в текст с потерями')
        self.assertEqual(png_size(images[0]['data']), (16, 8))


class SeeingRawWithLimitsTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING + 'limits = { image = { max_side = 4 } }\n'

    async def test_raw_is_encoded_then_fitted(self):
        content = await self.ask(await self.raw_chunk())
        images = self.parts(content, 'image')
        self.assertEqual(len(images), 1, repr(content)[:300])
        self.assertEqual(images[0]['media_type'], 'image/png')
        self.assertLessEqual(max(png_size(images[0]['data'])), 4, 'сырьё → png → доводка под пределы модели')


class NotExtensibleSeeingBmpTest(PoliticsStandCase):
    SETTINGS_TAIL = SEEING
    OVERRIDES = {('multimodal.policy', 'extensible'): False}

    async def test_bmp_becomes_a_deliverable_picture(self):
        content = await self.ask(self.binary(bmp_bytes(), 'image/bmp', 'bmp'))
        types = [part['media_type'] for part in self.parts(content, 'image')]
        self.assertEqual(len(types), 1, repr(content)[:300])
        self.assertIn(types[0], ('image/png', 'image/jpeg', 'image/gif', 'image/webp'))
        self.assertIn(f'{CONVERTED} (image/bmp) to a supported one ({types[0]})', self.text(content),
                      'нативное вложение после смены формата — с подписью перед ним')


class OpenAiChatImageTest(PoliticsStandCase):
    async def test_image_part_is_a_data_url(self):
        families = importlib.import_module(f'modules.{MODULE}.providers.families.openai_chat')
        knowledge = importlib.import_module(f'modules.{MODULE}.providers.knowledge')
        data = self.png_bytes()
        request = {'model': 'm', 'system': '', 'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'look at'},
            {'type': 'image', 'media_type': 'image/png', 'data': data, 'name': 'a.png'}]}]}
        body = json.loads(families.serialize(request, knowledge.DialectQuirks(name='generic')))
        parts = body['messages'][0]['content']
        self.assertEqual(parts[0], {'type': 'text', 'text': 'look at'})
        self.assertEqual(parts[1]['type'], 'image_url')
        self.assertEqual(parts[1]['image_url']['url'],
                         'data:image/png;base64,' + base64.b64encode(data).decode('ascii'))

    async def test_plain_content_stays_a_string(self):
        families = importlib.import_module(f'modules.{MODULE}.providers.families.openai_chat')
        knowledge = importlib.import_module(f'modules.{MODULE}.providers.knowledge')
        request = {'model': 'm', 'system': '', 'messages': [{'role': 'user', 'content': 'hi'}]}
        body = json.loads(families.serialize(request, knowledge.DialectQuirks(name='generic')))
        self.assertEqual(body['messages'][0]['content'], 'hi')


class OpenAttachmentByBytesTest(PoliticsStandCase):
    async def test_a_png_with_an_octet_hint_opens_as_ascii(self):
        agent = self.agent()
        chunk = self.binary(self.png_bytes(), 'application/octet-stream')
        self.add(agent, chunks=(TextChunk('see'), chunk))
        await self.settle(agent, seconds=30.0)
        tool = self.launch(agent, 'open_attachment', (('file_id', (chunk,)),))
        self.put_slot(agent, tool, tool='open_attachment')

        def text():
            for message in self.feed(agent):
                if self.meta_of(message).get('answer') is True and message.author == tool and message.chunks:
                    return self.text_of(message)
            return None
        ok = await self.wait_for(lambda: text() is not None, 30.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertNotIn('cannot be opened', text())
        self.assertGreater(len(text().strip()), 8)
