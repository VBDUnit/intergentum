# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка файлов `.inference_politics` всех модулей репозитория (просьба владельца 28.10: кривая политика бьёт по
голове при каждом прогоне тестов, а не всплывает письмами соседей).

Набор стенда — копии модуля инференса и каждого модуля репозитория, у которого есть папка `.inference_politics` (новый
модуль попадает под проверку сам). Каждый файл разбирается тем же разборщиком, что у инференса
(`modules/inference/conversion/rules.py`), на настоящем ядре с загруженными модулями — значит, утверждения условий
сверяются с реестром (`image.is_raster` и родня), а эффекторы `convert_direct` — с зарегистрированными. Файл не `.toml`
в папке инференс молча пропускает — здесь это тоже ошибка.

Чинит файл сессия модуля-владельца: формат — навык `content-modules` («Политика инференса»), образец —
`modules/images/.inference_politics/images.toml`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import base64
import dataclasses
import importlib
import io
import json
import os
import shutil
import struct
import tempfile
import tomllib
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel.entities.chunks import TextChunk
from kernel.multimodal import EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, AsyncSingleShotSession, Converter, Encoder
from kernel.multimodal import EffectorInputError, Field
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.stand.inference import _support
from tests.stand.inference._support import InferenceStandCase, MODULE, settings_text

FOLDER = '.inference_politics'
SUFFIX = '.toml'
MODULES_DIR = os.path.join(ROOT, 'modules')
_SET = []


class RefuseSpectrogram(AsyncSingleShotSession):
    async def process(self, input, parameters):
        raise EffectorInputError('test spectrogram renderer refused')


def owners():
    """Модули репозитория с папкой `.inference_politics`, по имени."""
    return sorted(name for name in os.listdir(MODULES_DIR)
                  if os.path.isdir(os.path.join(MODULES_DIR, name, FOLDER)) and name != MODULE)


def files_set():
    """Набор: копии инференса и модулей-владельцев политик — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-inference-politics-files-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (MODULE,) + tuple(owners()):
            shutil.copytree(os.path.join(MODULES_DIR, name), os.path.join(folder, name), ignore=ignore)
        _SET.append(folder)
    return _SET[0]


class PoliticsFilesTest(InferenceStandCase):
    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, files_set(), {name: {'critical': True} for name in (MODULE,) + tuple(owners())})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(os.path.join(files_set(), MODULE, 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    def problems(self, module):
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        folder = os.path.join(MODULES_DIR, module, FOLDER)
        found = []
        for name in sorted(os.listdir(folder)):
            where = f'modules/{module}/{FOLDER}/{name}'
            path = os.path.join(folder, name)
            if not os.path.isfile(path) or not name.endswith(SUFFIX):
                found.append(f'{where}: не файл {SUFFIX} — инференс его пропустит молча')
                continue
            try:
                with open(path, 'rb') as stream:
                    parsed = rules.parse_addition(ctx, tomllib.loads(stream.read().decode('utf-8')), f'{module}:{name}')
            except ValueError as error:                  # UnicodeDecodeError, TOMLDecodeError, RuleError
                found.append(f'{where}: {error}')
                continue
            for rule in parsed:
                if rule.kind == rules.CONVERT_DIRECT and ctx.kernel_get_effector_atomic(rule.effector) is None:
                    found.append(f'{where}: правило №{rule.index} — эффектора «{rule.effector}» нет в реестре')
        return found

    async def test_every_module_politics_file_is_valid(self):
        self.assertTrue(owners(), 'в репозитории есть модули с политикой инференса')
        for module in owners():
            with self.subTest(module=module):
                found = self.problems(module)
                self.assertEqual(found, [], f'политика инференса модуля «{module}» не принимается инференсом — '
                                            f'чинит сессия модуля (формат: навык content-modules):\n' +
                                            '\n'.join(found))

    async def test_scene_revisions_keep_the_name_and_explicit_frame(self):
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        knowledge = importlib.import_module(f'modules.{MODULE}.providers.knowledge')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        scene = m3d.Scene()
        scene.add_box(name='body', parent=masks.container(scene))
        original = self.acts.kernel_create_binary_chunk_from_bytes_atomic(m3d.encode_m3d(scene), type_hint='model/x-m3d',
                                                                          extension='m3d')
        effectors = self.kernel.multimodal
        apply = effectors.kernel_get_effector_atomic('processor_model_apply')
        revision = await apply.invoke_async(original, {'steps': [{'op': 'create', 'type': 'EMPTY', 'name': 'anchor'}]})
        render = effectors.kernel_get_effector_atomic('converter_model_render')
        preview = await render.invoke_async(revision, {'views': 'front', 'width': 64, 'height': 64, 'hardware': False})
        report = TextChunk('Created anchor')
        messages = (SimpleNamespace(chunks=(original,)), SimpleNamespace(chunks=(report, revision)),
                    SimpleNamespace(chunks=(preview,)))
        provider = SimpleNamespace(name='test', family='OPENAI_CHAT')
        model = knowledge.ModelInfo(name='seeing', context_window=8192, max_output=1024,
                                    tools_placement='native', continuation_style='none',
                                    modalities=('text', 'image'))
        with _support.as_module(MODULE):
            forms = await prepare.prepare_async(ctx, messages, provider, model, 0)
        self.assertEqual(forms[str(original.id)].media_type, 'image/png')
        self.assertEqual(forms[str(preview.id)].media_type, 'image/png')
        result = forms[str(revision.id)]
        self.assertEqual((result.kind, result.text), (prepare.FORM_STUB, revision.visible_name))

    def make_snapshot_kernel(self, **overrides):
        return super().make_snapshot_kernel(block_header_size=4096, **overrides)

    def media_model(self, limits=None):
        knowledge = importlib.import_module(f'modules.{MODULE}.providers.knowledge')
        return knowledge.ModelInfo(name='media', context_window=8192, max_output=1024, tools_placement='native',
                                   continuation_style='none', modalities=('text', 'image', 'audio', 'video'),
                                   limits=limits or {})

    def media_family(self, formats):
        family = importlib.import_module(f'modules.{MODULE}.providers.families.family')
        base = importlib.import_module(f'modules.{MODULE}.providers.families.base')

        class MediaFamily(family.Family):
            name = 'STAND_MEDIA'
            native_types = frozenset(formats)

            def serialize(self, request, quirks):
                return [(part['type'], part['media_type'], base64.b64encode(part['data']))
                        for part in request['messages'][0]['content'] if part['type'] != 'text']

        adapter = MediaFamily()
        self.enterContext(mock.patch.dict(base.FAMILIES, {adapter.name: adapter}))
        return adapter

    async def media_form(self, chunk, model, family, economy=0):
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        provider = SimpleNamespace(name='test', family=family)
        messages = (SimpleNamespace(chunks=(chunk,)),)
        with _support.as_module(MODULE):
            forms = await prepare.prepare_async(ctx, messages, provider, model, economy)
        return forms[str(chunk.id)]

    def sample_wav(self, frames=6000):
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as stream:
            stream.setparams((2, 2, 8000, 0, 'NONE', 'not compressed'))
            stream.writeframes(bytes(frames * 4))
        return self.acts.kernel_create_binary_chunk_from_bytes_atomic(buffer.getvalue(), type_hint='audio/wav',
                                                                     extension='wav')

    def record_conversions(self):
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        convert = prepare._convert_async
        calls = []

        async def record(ctx, rule, chunk, content_type, data, **options):
            result = await convert(ctx, rule, chunk, content_type, data, **options)
            calls.append((rule.effector or rule.target, chunk, result))
            return result

        self.enterContext(mock.patch.object(prepare, '_convert_async', side_effect=record))
        return calls

    async def test_video_overview_reports_delivered_samples_or_container_tracks(self):
        video = Path(__file__).resolve().parents[1] / 'video_audio' / 'golden' / 'video.mkv'
        source = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            video.read_bytes(), type_hint='video/x-matroska', extension='mkv')
        calls = self.record_conversions()
        seeing = dataclasses.replace(self.media_model(), modalities=('text', 'image'))
        image = await self.media_form(source, seeing, 'OPENAI_CHAT')
        self.assertEqual((image.kind, image.media_type, image.name), ('native', 'image/png', source.visible_name))
        self.assertIn('Storyboard contains 4 distinct sampled video frames.', image.note)
        self.assertIn('Sampled 0:00:00.000', image.note)
        self.assertIn('Audio tracks: 0 (', image.note)
        self.assertIn('Subtitle tracks: 0 (', image.note)
        self.assertIn('Frame captions use subtitle track 0.', image.note)

        calls.clear()
        blind = dataclasses.replace(seeing, modalities=('text',))
        text = await self.media_form(source, blind, 'OPENAI_CHAT')
        self.assertIn(f'Video {source.visible_name!r}. No video frames or audio are attached.', text.text)
        self.assertIn('Audio tracks: 0 (', text.text)
        self.assertNotIn('converter_video_overview_frames', [name for name, _, _ in calls])

        calls.clear()
        tiny = dataclasses.replace(seeing, limits={'image': {'max_bytes': 1}})
        failed_image = await self.media_form(source, tiny, 'OPENAI_CHAT')
        self.assertIn('converter_video_overview_frames', [name for name, _, _ in calls])
        self.assertEqual(failed_image.kind, 'text')
        self.assertIn('Subtitle tracks: 0 (', failed_image.text)
        self.assertNotIn('Storyboard contains', failed_image.note)

    async def test_waveform_delivers_png_through_image_policy_and_the_wire_adapter(self):
        calls = self.record_conversions()
        wav = self.sample_wav()
        limits = {'image': {'max_side': 800, 'formats': ['image/png'], 'max_count': 4}}
        model = dataclasses.replace(self.media_model(limits), modalities=('text', 'image'))
        output = await self.media_form(wav, model, 'OPENAI_CHAT')
        self.assertEqual((output.kind, output.media_type), ('native', 'image/png'))
        self.assertEqual(struct.unpack('>II', output.data[16:24]), (800, 400))
        transitions = [name for name, _, result in calls if result is not None and result[0].id != result[1].id]
        self.assertEqual(transitions, ['audio/pcm_s16', 'converter_audio_spectrogram', 'processor_image_fit',
                                       'encoder_image_png'])
        pcm = calls[0][2][1]
        regular = await self.media_form(pcm, dataclasses.replace(model, limits={}), 'OPENAI_CHAT')
        self.assertEqual((regular.kind, regular.media_type), ('native', 'image/png'))
        self.assertEqual(struct.unpack('>II', regular.data[16:24]), (1414, 707))
        view = importlib.import_module(f'modules.{MODULE}.build.view')
        adapter = importlib.import_module(f'modules.{MODULE}.providers.families.openai_chat')
        quirks = importlib.import_module(f'modules.{MODULE}.state').DIALECTS['openai']
        content = view.content(SimpleNamespace(chunks=(wav,)), {str(wav.id): output})
        body = json.loads(adapter.serialize({'model': model.name, 'messages': [{'role': 'user', 'content': content}]},
                                           quirks))
        caption, image = body['messages'][0]['content']
        self.assertIn(wav.visible_name, caption['text'])
        url = image['image_url']['url']
        self.assertTrue(url.startswith('data:image/png;base64,'))
        self.assertEqual(base64.b64decode(url.split(',', 1)[1]), output.data)

    async def test_spectrogram_skips_render_for_limits_mime_economy_and_missing_encoder(self):
        calls = self.record_conversions()
        wav = self.sample_wav()
        model = dataclasses.replace(self.media_model(), modalities=('text', 'image'))
        jpeg_only = self.media_family(('image/jpeg',))
        for limits, family, economy in (({'max_side': 150}, 'OPENAI_CHAT', 0),
                                        ({'max_bytes': 1}, 'OPENAI_CHAT', 0),
                                        ({}, jpeg_only.name, 0), ({}, 'OPENAI_CHAT', 2)):
            with self.subTest(limits=limits, family=family, economy=economy):
                output = await self.media_form(wav, dataclasses.replace(model, limits={'image': limits}), family,
                                               economy=economy)
                self.assertEqual(output.kind, 'text')
                self.assertIn('ASCII spectrogram', output.text)
        with _support.as_module('images'):
            self.kernel.multimodal.kernel_delete_effector_atomic('encoder_image_png')
        missing = await self.media_form(wav, model, 'OPENAI_CHAT')
        self.assertTrue(missing.text.startswith('ASCII spectrogram'))
        self.assertNotIn('converter_audio_spectrogram', [name for name, _, _ in calls])

    async def test_late_png_refusal_uses_the_same_pcm_without_decoding_again(self):
        calls = self.record_conversions()
        with _support.as_module('images'):
            self.kernel.multimodal.kernel_delete_effector_atomic('encoder_image_png')
            session = importlib.import_module('modules.images.effectors.codecs').PngEncodeSession
            self.kernel.multimodal.kernel_register_effector_atomic(Encoder(
                name='encoder_image_png', session=session, input_types=('image/bgra8',), output_types=('image/png',),
                parameters=(Field('level', 'int', default=99), Field('native', 'bool', default=False)),
                routable=True, lossy=False, lossless_compression=True, lossy_compression=False,
                execution=EXECUTION_POOL_ONLY, cost=1, max_duration=10.0))
        model = dataclasses.replace(self.media_model(), modalities=('text', 'image'))
        output = await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
        self.assertEqual(output.kind, 'text')
        self.assertTrue(output.text.startswith('ASCII spectrogram'))
        decoded, = [conversion[1] for name, _, conversion in calls if name == 'audio/pcm_s16']
        self.assertIn(('encoder_image_png', None), [(name, result) for name, _, result in calls])
        rendered_pcm, = [chunk for name, chunk, _ in calls if name == 'converter_audio_spectrogram']
        text_pcm, = [chunk for name, chunk, _ in calls if name == 'converter_audio_spectrogram_text']
        self.assertEqual(decoded.id, rendered_pcm.id)
        self.assertEqual(decoded.id, text_pcm.id)

    async def test_render_refusal_tries_text_without_setting_up_png_encoding(self):
        calls = self.record_conversions()
        with _support.as_module('video_audio'):
            self.kernel.multimodal.kernel_delete_effector_atomic('converter_audio_spectrogram')
            self.kernel.multimodal.kernel_register_effector_atomic(Converter(
                name='converter_audio_spectrogram', session=RefuseSpectrogram,
                pairs={'audio/pcm_s16': 'image/bgra8'}, parameters=(Field('axes', 'bool', default=False),),
                routable=False, lossy=True, execution=EXECUTION_IN_PROCESS_ONLY, max_duration=5.0))
        model = dataclasses.replace(self.media_model(), modalities=('text', 'image'))
        output = await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
        self.assertEqual(output.kind, 'text')
        self.assertTrue(output.text.startswith('ASCII spectrogram'))
        self.assertIn(('converter_audio_spectrogram', None), [(name, result) for name, _, result in calls])
        self.assertNotIn('encoder_image_png', [name for name, _, _ in calls])

    async def test_final_when_respects_operator_terminals_and_the_speculative_pass_budget(self):
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        state = importlib.import_module(f'modules.{MODULE}.state')
        model = dataclasses.replace(self.media_model({'image': {'max_side': 800}}), modalities=('text', 'image'))
        calls = self.record_conversions()
        with mock.patch.object(state.SETTINGS.multimodal.policy, 'max_passes', 3):
            output = await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
        self.assertTrue(output.text.startswith('ASCII spectrogram'))
        self.assertIn('processor_image_fit', [name for name, _, _ in calls])
        self.assertNotIn('encoder_image_png', [name for name, _, _ in calls])

        bgra = {'assert': 'dict.value_asserts', 'key': 'type',
                'inner': {'assert': 'str.value_in', 'values': ['image/bgra8']}}
        for terminal in ('stub', 'drop', 'error'):
            policy = rules.parse_rules(state.CTX, [{'when': bgra, 'action': terminal}], '[multimodal.policy]',
                                       operator=True)
            with mock.patch.object(state, 'POLICY_GLOBAL', policy), self.subTest(terminal=terminal):
                if terminal == 'error':
                    with self.assertRaises(prepare.PolicyChunkError):
                        await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
                else:
                    output = await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
                    self.assertEqual(output.kind, terminal)

    async def test_final_png_dimensions_are_checked_after_an_operator_resize(self):
        prepare_state = importlib.import_module(f'modules.{MODULE}.state')
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        when = {'assert': 'bool.all', 'inners': [
            {'assert': 'dict.value_asserts', 'key': 'type',
             'inner': {'assert': 'str.value_in', 'values': ['image/bgra8']}},
            {'assert': 'dict.value_asserts', 'key': 'chunk',
             'inner': {'assert': 'image.measure', 'measure_name': 'width',
                       'inner': {'assert': 'num.greater_than', 'value': 200}}},
        ]}
        policy = rules.parse_rules(prepare_state.CTX, [{'when': when, 'action': {
            'kind': 'convert_direct', 'effector': 'processor_image_fit', 'parameters': {'max_side': 200},
        }}], '[multimodal.policy]', operator=True)
        model = dataclasses.replace(self.media_model(), modalities=('text', 'image'))
        calls = self.record_conversions()
        with mock.patch.object(prepare_state, 'POLICY_GLOBAL', policy):
            output = await self.media_form(self.sample_wav(), model, 'OPENAI_CHAT')
        encoded, = [result[1] for name, _, result in calls if name == 'encoder_image_png']
        self.assertEqual(struct.unpack('>II', bytes(await encoded.read_async(16, 8))), (200, 100))
        self.assertEqual(output.kind, 'text')
        self.assertTrue(output.text.startswith('ASCII spectrogram'))

    async def test_media_delivery_and_cache_respect_family_and_limits(self):
        adapter = self.media_family(('video/mp4', 'image/png'))
        data = (Path(ROOT) / 'tests/stand/video_audio/golden/video.mp4').read_bytes()
        chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='application/octet-stream',
                                                                     extension='mp4')
        model = self.media_model()
        storyboard = await self.media_form(chunk, model, 'OPENAI_CHAT')
        self.assertEqual(storyboard.media_type, 'image/png')
        original = await self.media_form(chunk, model, adapter.name)
        self.assertEqual((original.media_type, original.data), ('video/mp4', data))
        view = importlib.import_module(f'modules.{MODULE}.build.view')
        content = view.content(SimpleNamespace(chunks=(chunk,)), {str(chunk.id): original})
        self.assertEqual(adapter.serialize({'messages': [{'content': content}]}, None),
                         [('video', 'video/mp4', base64.b64encode(data))])
        smaller = dataclasses.replace(model, limits={'video': {'max_side': 32}})
        self.assertEqual((await self.media_form(chunk, smaller, adapter.name)).media_type, 'image/png')
        self.assertEqual((await self.media_form(chunk, model, adapter.name)).data, data)

    def test_direct_rule_can_select_parameters_from_a_model_section(self):
        state = importlib.import_module(f'modules.{MODULE}.state')
        prepare = importlib.import_module(f'modules.{MODULE}.conversion.prepare')
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        action = {'kind': 'convert_direct', 'effector': 'processor_audio_fit', 'parameters': '{{model.limits.audio}}'}
        supplied = {'sample_rates': [], 'max_bytes': 0, 'formats': ['audio/wav']}
        data = {'model': {'limits': {'audio': supplied}}}
        original = rules.parse_rule(state.CTX, {'action': action}, 'test', 1, operator=True)
        self.assertEqual(prepare.parameters_of(original, data), supplied)

        projection = action | {'parameter_keys': ['sample_rates', 'max_bytes', 'max_channels']}
        selected = rules.parse_rule(state.CTX, {'action': projection}, 'test', 2)
        self.assertEqual(prepare.parameters_of(selected, data), {'sample_rates': [], 'max_bytes': 0})
        self.assertEqual(prepare.parameters_of(selected, {}), {})
        self.assertIsNone(prepare.parameters_of(selected, {'model': {'limits': {'audio': 'invalid'}}}))

        for bad in ([], 'sample_rates', ['max_bytes', 'max_bytes'], [None]):
            with self.subTest(keys=bad), self.assertRaisesRegex(rules.RuleError, 'parameter_keys'):
                rules.parse_rule(state.CTX, {'action': action | {'parameter_keys': bad}}, 'test', 3)
        with self.assertRaisesRegex(rules.RuleError, 'parameter_keys'):
            rules.parse_rule(state.CTX, {'action': {'kind': 'convert_auto', 'parameter_keys': ['max_bytes']}},
                             'test', 4)

    async def test_audio_conversion_checks_encoded_result_before_advancing(self):
        adapter = self.media_family(('audio/wav',))
        chunk = self.sample_wav()
        direct = self.media_model({'audio': {'sample_rates': [8000]}})
        original = await self.media_form(chunk, direct, adapter.name)
        self.assertEqual(original.data, bytes(await chunk.read_all_async()))
        fitted = self.media_model({'audio': {'sample_rates': [16000], 'max_channels': 1, 'max_duration_sec': 1,
                                             'formats': ['audio/wav']}})
        output = await self.media_form(chunk, fitted, adapter.name)
        self.assertEqual(output.media_type, 'audio/wav')
        with wave.open(io.BytesIO(output.data)) as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getnframes()), (16000, 1, 12000))
        view = importlib.import_module(f'modules.{MODULE}.build.view')
        content = view.content(SimpleNamespace(chunks=(chunk,)), {str(chunk.id): output})
        self.assertEqual(adapter.serialize({'messages': [{'content': content}]}, None),
                         [('audio', 'audio/wav', base64.b64encode(output.data))])
        wav = self.sample_wav(frames=32)
        decoder = self.kernel.multimodal.kernel_get_effector_atomic('decoder_audio_wav')
        pcm = await decoder.invoke_async(wav)
        too_small = self.media_model({'audio': {'sample_rates': [8000], 'max_bytes': pcm.size}})
        for source in (wav, pcm):
            with self.subTest(source=source.type_hint):
                fallback = await self.media_form(source, too_small, adapter.name)
                self.assertEqual(fallback.kind, 'text')
                self.assertIn('spectrogram', fallback.text.lower())

    async def test_sound_to_text_builds_native_ascii_from_wav_and_pcm(self):
        wav = self.sample_wav()
        decoder = self.kernel.multimodal.kernel_get_effector_atomic('decoder_audio_wav')
        pcm = await decoder.invoke_async(wav)
        model = dataclasses.replace(self.media_model(), modalities=('text',))
        view = importlib.import_module(f'modules.{MODULE}.build.view')
        for chunk in (wav, pcm):
            normal = await self.media_form(chunk, model, 'OPENAI_CHAT')
            economical = await self.media_form(chunk, model, 'OPENAI_CHAT', economy=2)
            for form, rows in ((normal, 60), (economical, 24)):
                self.assertEqual(form.kind, 'text')
                content = view.content(SimpleNamespace(chunks=(chunk,)), {str(chunk.id): form})
                self.assertIn('ASCII spectrogram', content)
                self.assertIn(f'{rows} rows of', content)
                self.assertIn('digital silence', content)
            self.assertLess(len(economical.text), len(normal.text))

    async def test_mp3_uses_a_compatible_encoder_and_checks_actual_sample_rate(self):
        adapter = self.media_family(('audio/mpeg',))
        chunk = self.sample_wav()
        allowed = self.media_model({'audio': {'sample_rates': [16000], 'max_duration_sec': 1}})
        output = await self.media_form(chunk, allowed, adapter.name)
        self.assertEqual(output.media_type, 'audio/mpeg')
        self.assertGreater(len(output.data), 4096)
        encoded = self.acts.kernel_create_binary_chunk_from_bytes_atomic(output.data, type_hint='audio/mpeg',
                                                                       extension='mp3')
        analyzer = self.kernel.multimodal.kernel_get_effector_atomic('analyzer_audio_sample_rate')
        self.assertEqual((await analyzer.invoke_async(encoded))['value'], 16000)
        forbidden = self.media_model({'audio': {'sample_rates': [8000]}})
        fallback = await self.media_form(chunk, forbidden, adapter.name)
        self.assertEqual(fallback.kind, 'text')
        self.assertIn('spectrogram', fallback.text.lower())

    async def test_a_broken_file_is_caught(self):
        """Проверка видит то, что должна: псевдосинтаксис строкой, неизвестное утверждение, лишний файл."""
        rules = importlib.import_module(f'modules.{MODULE}.conversion.rules')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        for text in ('[[conversion]]\nwhen = "chunk.type == \'image/png\'"\naction = "stub"\n',
                     '[[conversion]]\nwhen = { assert = "no.such_assertion" }\naction = "stub"\n',
                     '[[conversion]]\naction = "convert_direct(encoder_image_png)"\n',
                     '[[conversion]]\naction = "stub"\nresult_when = { assert = "const.true" }\n',
                     '[[conversion]]\naction = { kind = "convert_auto" }\nresult_when = "invalid"\n',
                     '[[conversion]]\naction = "stub"\nfinal_when = { assert = "const.true" }\n',
                     '[[conversion]]\naction = { kind = "convert_auto" }\nfinal_when = "invalid"\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rules.parse_addition(ctx, tomllib.loads(text), 'probe:bad.toml')
