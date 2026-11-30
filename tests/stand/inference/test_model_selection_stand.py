# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выбор назначения запроса через настоящий HTTP и акт каталога."""
import importlib
import json
import os

from kernel.entities.chunks import TextChunk
from tests._support import world
from tests._support.settings import current_settings_path
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.stand.graphics3d.test_inference_overview import MODULES, module_set
from tests.stand.inference._http_stub import HttpStub, Reply, sse_parts
from tests.stand.inference._support import MODULE, TESTER, InferenceStandCase, as_module, settings_text, settings_path
from tests.stand.inference.test_openai_stand import OpenAIStandCase, fixture, lab_section


def models(body, **options):
    return Reply(200, [json.dumps(body)], content_type='application/json', **options)


def loaded(key, instance=None, vision=False):
    return {'key': key, 'type': 'llm', 'capabilities': {'vision': vision},
            'loaded_instances': [] if instance is None else
            [{'id': instance, 'config': {'context_length': 19920}}]}


class AutomaticModelCase(OpenAIStandCase):
    async def start(self, catalogues, *, dialect='lmstudio', pattern='*', family='OPENAI_CHAT', model='',
                    chat_path='/v1/chat/completions', replies=()):
        self.stub = HttpStub()
        self.addCleanup(self.stub.close)
        for path, catalogues_for_path in catalogues.items():
            self.stub.on(path, *catalogues_for_path)
        self.stub.on(chat_path, *(replies or (Reply(200, sse_parts(fixture('content.sse'))),)))
        base_url = self.stub.base_url.removesuffix('/v1') if family == 'OLLAMA_NATIVE' else self.stub.base_url
        self.SETTINGS_TAIL = lab_section(base_url, dialect=dialect, model=model, family=family).replace(
            'models = ["*"]', f'models = ["{pattern}"]')
        await InferenceStandCase.asyncSetUp(self)

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(settings_path(), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, default='lab', **kwargs))

    async def unavailable(self, reason):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        code = 'inference.provider_unavailable'
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code), 5.0))
        self.assertIn(reason, str(self.notifications(self.kernel, code)[0].payload))
        self.assertFalse(any(method == 'POST' for method, *_ in self.stub.requests))


class SwitchModelTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/api/v1/models': (models({'models': [loaded('small', 'small')]}),
                                             models({'models': [loaded('small'),
                                                               loaded('vision', 'vision-instance', True)]}))})

    async def test_current_instance_after_switch(self):
        await self.wait_for(lambda: any(r[1] == '/api/v1/models' for r in self.stub.requests), 5.0)
        agent = self.lab_agent()
        self.add(agent, 'look')
        await self.settle(agent)
        self.assertEqual(self.posted()[2]['model'], 'vision-instance')


class SwitchWithAttachmentsTest(SwitchModelTest):
    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(f'{module_set()}/inference/settings.toml', 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, default='lab', **kwargs))

    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        # Проверяем выбор экземпляра и доставку обоих PNG. Семь видов STL рендерятся штатным конвертером.
        path = current_settings_path(self.settings_dir, 'graphics3d')
        world.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, '[views]\nsize = 64\n')
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in MODULES})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    async def test_current_instance_after_switch(self):
        self.assertTrue(await self.wait_for(lambda: self.stub.requests, 5.0))
        image_lib = importlib.import_module('modules.images.lib.microimg')
        png = image_lib.encode_png(image_lib.make_frame(8, 8, 'bgra8', b'\x10\x20\x30\xff' * 64))
        stl = b'''solid triangle
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 1 0 0
vertex 0 1 1
endloop
endfacet
endsolid triangle'''
        image = self.acts.kernel_create_binary_chunk_from_bytes_atomic(png, type_hint='image/png', extension='png')
        mesh = self.acts.kernel_create_binary_chunk_from_bytes_atomic(stl, type_hint='model/stl', extension='stl')
        agent = self.lab_agent()
        self.add(agent, chunks=(TextChunk('look at both'), image, mesh))
        await self.settle(agent, seconds=30.0)
        body = self.posted()[2]
        self.assertEqual(body['model'], 'vision-instance')
        parts = [part for item in body['messages'] if isinstance(item.get('content'), list)
                 for part in item['content'] if part['type'] == 'image_url']
        self.assertEqual(len(parts), 2, repr(body)[:1000])
        self.assertTrue(all(part['image_url']['url'].startswith('data:image/png;base64,') for part in parts))
        with as_module(TESTER):
            card = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_provider_for', agent)
        self.assertEqual((card['model'], card['context_window']), ('vision-instance', 19920))


class QueuedModelTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/api/v1/models': (models({'models': [loaded('small', 'small')]}),)}, replies=(
            Reply(200, sse_parts(fixture('content.sse')), pause=0.2), Reply(200, sse_parts(fixture('content.sse')))))

    async def test_queue_uses_instance_loaded_after_wait_started(self):
        first = self.lab_agent()
        self.add(first, 'occupy the slot')
        self.assertTrue(await self.wait_for(lambda: self.requests, 5.0))
        agent = self.agent(adjust={'provider': {'provider': 'lab', 'model': {'name': ['small', 'vision-instance']}}})
        self.add(agent, 'look')
        ctx = importlib.import_module('modules.inference.state').CTX
        meta = ctx.kernel_find_activity_atomic(agent).meta
        self.assertTrue(await self.wait_for(lambda: meta.find_visible('inference.phase')[1] == 'queued', 5.0))
        self.stub.on('/api/v1/models', models({'models': [loaded('small'), loaded('vision', 'vision-instance', True)]}))
        await self.settle(first)
        await self.settle(agent)
        self.assertEqual((self.posted(0)[2]['model'], self.posted(1)[2]['model']), ('small', 'vision-instance'))


class FreeCatalogTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/v1/models': (models({'data': [{'id': 'paid'}, {'id': 'free:free'}]}),)},
                         dialect='openrouter', pattern='*:free')

    async def test_filter_uses_only_the_eligible_model(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        self.assertEqual(self.posted()[2]['model'], 'free:free')


class ManyModelsTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/v1/models': (models({'data': [{'id': 'z'}, {'id': 'a'}]}),)}, dialect='openrouter')

    async def test_cloud_candidates_do_not_get_a_priority_from_catalog_order(self):
        await self.unavailable('a, z')


class PartialCatalogTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/v1/models': (models({'data': [{'id': 'first'}], 'has_more': True}),)},
                         dialect='anthropic', family='ANTHROPIC')

    async def test_partial_catalogue_cannot_prove_uniqueness(self):
        await self.unavailable('каталог моделей неизвестен или неполон')


class ExplicitRouteTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({}, dialect='openrouter', model='openrouter/auto')

    async def test_route_and_reported_model_are_both_preserved(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        usage = self.meta_of(self.answers(agent)[0])['inference.usage']
        self.assertEqual(self.posted()[2]['model'], 'openrouter/auto')
        self.assertEqual((usage['model'], usage['reported_model']), ('openrouter/auto', 'qwen-905'))


class UnreportedModelTest(AutomaticModelCase):
    async def asyncSetUp(self):
        parts = sse_parts(fixture('content.sse').replace('"model":"qwen-905",', ''))
        await self.start({}, dialect='openrouter', model='openrouter/auto', replies=(Reply(200, parts),))

    async def test_missing_identity_stays_unknown(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        self.assertIsNone(self.meta_of(self.answers(agent)[0])['inference.usage']['reported_model'])


class MultipleInstancesTest(AutomaticModelCase):
    async def asyncSetUp(self):
        model = loaded('qwen', 'instance-a', True)
        model['loaded_instances'].append({'id': 'instance-b', 'config': {'context_length': 8000}})
        await self.start({'/api/v1/models': (models({'models': [model]}),)})

    async def test_two_instances_of_one_key_are_ambiguous(self):
        await self.unavailable('instance-a, instance-b')


class ZeroInstancesTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/api/v1/models': (models({'models': [loaded('cached')]}),)})

    async def test_downloaded_model_is_not_selected(self):
        await self.unavailable('нет подходящей загруженной модели')


class UnknownLoadedStateTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/v1/models': (models({'data': [{'id': 'cached'}]}),)})

    async def test_generic_catalogue_cannot_prove_loading(self):
        await self.unavailable('не удалось подтвердить загрузку')


class LlamaRouterTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/models': (models({'data': [
            {'id': 'cached', 'status': {'value': 'unloaded'}},
            {'id': 'loaded', 'status': {'value': 'loaded'}}]}),)}, dialect='llamacpp')

    async def test_uses_running_route(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        self.assertEqual(self.posted()[2]['model'], 'loaded')


class LlamaSingleTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/v1/models': (models({'data': [
            {'id': 'pinned', 'meta': {'n_ctx_train': 131072}}]}),)}, dialect='llamacpp')

    async def test_uses_native_single_model(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        self.assertEqual(self.posted()[2]['model'], 'pinned')


class OllamaRunningTest(AutomaticModelCase):
    async def asyncSetUp(self):
        await self.start({'/api/ps': (models({'models': [{'name': 'vision:tag', 'context_length': 8192}]}),),
                          '/api/tags': (models({'models': [{'name': 'cached'}]}),),
                          '/api/show': (models({'capabilities': ['completion', 'vision']}),)},
                         dialect='ollama', family='OLLAMA_NATIVE', chat_path='/api/chat',
                         replies=(models({'model': 'vision:tag', 'message': {'content': 'hello'}, 'done': True}),))

    async def test_running_name_and_show_card(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        path, _, body = self.posted()
        self.assertEqual((path, body['model']), ('/api/chat', 'vision:tag'))
        with as_module(TESTER):
            card = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_provider_for', agent)
        self.assertEqual(card['context_window'], 8192)
        self.assertIn('image/png', card['accepted_types'])
