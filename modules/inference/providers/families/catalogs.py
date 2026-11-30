# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живой опрос моделей поставщика (арх §4.1 слой 2; ТЗ 2.2д §2): источники списка моделей и единый вид сведений.

`ModelFacts` — что поставщик сказал о модели: имя (то, по которому идёт запрос генерации), загружена ли, окно и
модальности входа. Окно — то, с которым модель **загружена**; не загружена или неизвестно — `0` (слой молчит):
предел обучения окном не считается — движок при загрузке по требованию берёт своё умолчание, и предел завысил бы окно.
Модальности — пусто, если поставщик не сказал.

Источник (`ModelSource`) — адрес относительно адреса провайдера и разбор ответа. Какие источники у поставщика и в каком
порядке — поле диалекта `models_sources` (`data/dialects.toml`; пусто — `openai`): тело акта спрашивает их по
порядку, первый ответивший даёт список. Для нативных каталогов порядок показа — загруженные первыми. Селекция проверяет их статус явно.
JSON здесь — чужой протокол (граница линтера `modules/inference/providers/`)."""
import dataclasses
import json
import re
from urllib.parse import urlsplit

TEXT_PLAIN = 'text/plain'
MODALITY_TEXT = 'text'
MODALITY_IMAGE = 'image'
VISION = (MODALITY_TEXT, MODALITY_IMAGE)
TEXT_ONLY = (MODALITY_TEXT,)
API_SUFFIX = '/v1'


@dataclasses.dataclass(frozen=True)
class ModelFacts:
    name: str
    loaded: bool | None = None
    context_window: int = 0
    modalities: tuple = ()
    instances: tuple = ()
    base_name: str = ''

    def as_value(self):
        """Значение на границе акта — словарь простых типов."""
        return {'name': self.name, 'loaded': self.loaded, 'context_window': self.context_window,
                'modalities': list(self.modalities), 'instances': list(self.instances)}

    @classmethod
    def of_value(cls, value):
        """Обратно из значения акта: строка — только имя, словарь — со сведениями."""
        if isinstance(value, str):
            return cls(name=value)
        window = value.get('context_window') or 0
        loaded = value.get('loaded')
        return cls(name=str(value['name']), loaded=loaded if isinstance(loaded, bool) else None,
                   context_window=window if isinstance(window, int) and not isinstance(window, bool) else 0,
                   modalities=tuple(str(item) for item in value.get('modalities') or ()),
                   instances=tuple(tuple(item) for item in value.get('instances') or ()))


def _positive(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _items(text, key):
    body = json.loads(text) if isinstance(text, str) else text
    items = body.get(key) if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise ValueError(f'список моделей: нет массива «{key}»')
    if any(not isinstance(item, dict) for item in items):
        raise ValueError(f'список моделей: элемент массива «{key}» не объект')
    return items


def loaded_first(facts):
    return sorted(facts, key=lambda item: not item.loaded)


class ModelSource:
    name = ''
    reports_loaded = False
    items_key = 'data'
    id_key = 'id'

    def read(self, text, headers):
        document = json.loads(text)
        facts = self.parse(document)
        entries = _items(document, self.items_key)
        complete = all(isinstance(item.get(self.id_key), str) and item[self.id_key] for item in entries)
        more = any(document.get(key) for key in ('has_more', 'nextPageToken', 'next_page_token',
                                                'next_token', 'nextToken', 'next'))
        link = headers.get('link', headers.get('Link', ''))
        return facts, bool(complete and not more and 'rel="next"' not in link and 'rel=next' not in link)

    def url(self, base_url):
        raise NotImplementedError

    def parse(self, text):
        """Ответ источника → `[ModelFacts]`; ответ не того вида — `ValueError` (тело акта спросит следующий)."""
        raise NotImplementedError


class OpenAIModels(ModelSource):
    """`GET /models` OpenAI-совместимых: имена (`data[].id`). Поля совместимых поставщиков, если есть: окно —
    `context_length` (OpenRouter) или `max_model_len` (vLLM: окно, с которым сервер поднят); модальности —
    `architecture.input_modalities` (OpenRouter). Модель облака или сервера списка — работающая."""
    name = 'openai'

    def url(self, base_url):
        return base_url.rstrip('/') + '/models'

    def parse(self, text):
        out = []
        for item in _items(text, 'data'):
            if not isinstance(item.get('id'), str):
                continue
            architecture = item.get('architecture') if isinstance(item.get('architecture'), dict) else {}
            modalities = architecture.get('input_modalities')
            output = architecture.get('output_modalities')
            if isinstance(output, list) and output and 'text' not in output:
                continue
            out.append(ModelFacts(
                name=item['id'], context_window=_positive(item.get('context_length')) or _positive(
                    item.get('max_model_len')),
                modalities=tuple(str(kind) for kind in modalities) if isinstance(modalities, list) else ()))
        return out


class _LMStudio(ModelSource):
    path = ''
    reports_loaded = True

    def url(self, base_url):
        root = base_url.rstrip('/')
        if root.endswith(API_SUFFIX):
            root = root[:-len(API_SUFFIX)]
        return root + self.path


class LMStudioV1(_LMStudio):
    """LM Studio `/api/v1/models`: все скачанные модели. Имя — `key`; `type` — `llm` | `embedding` (вторые в список
    не идут: генерацией они не отвечают); зрение — `capabilities.vision`; окно загруженной —
    `loaded_instances[].config.context_length` (экземпляров несколько — меньшее)."""
    name = 'lmstudio_v1'
    path = '/api/v1/models'
    items_key = 'models'
    id_key = 'key'
    SKIPPED = frozenset(('embedding', 'embeddings', 'decision'))

    def parse(self, text):
        out = []
        for item in _items(text, 'models'):
            if not isinstance(item.get('key'), str) or item.get('type') in self.SKIPPED:
                continue
            reported = item.get('loaded_instances')
            instances = []
            complete = isinstance(reported, list)
            for entry in reported if complete else ():
                if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id']:
                    complete = False
                    continue
                config = entry.get('config')
                window = _positive(config.get('context_length')) if isinstance(config, dict) else 0
                instances.append((entry['id'], window))
            capabilities = item.get('capabilities')
            vision = capabilities.get('vision') if isinstance(capabilities, dict) else None
            out.append(ModelFacts(name=item['key'], loaded=bool(instances) if complete else None,
                                  context_window=min((window for _, window in instances if window), default=0),
                                  modalities=() if not isinstance(vision, bool) else VISION if vision else TEXT_ONLY,
                                  instances=tuple(instances)))
        return loaded_first(out)


class LMStudioV0(_LMStudio):
    """LM Studio `/api/v0/models` (старый вид): имя — `id`; `type` — `llm` | `vlm` | `embeddings`; `state`;
    окно загруженной — `loaded_context_length`."""
    name = 'lmstudio_v0'
    path = '/api/v0/models'
    KINDS = {'vlm': VISION, 'llm': TEXT_ONLY}

    def parse(self, text):
        out = []
        for item in _items(text, 'data'):
            if not isinstance(item.get('id'), str) or item.get('type') in LMStudioV1.SKIPPED:
                continue
            status = item.get('state')
            loaded = status == 'loaded' if status in ('loaded', 'not-loaded') else None
            out.append(ModelFacts(name=item['id'], loaded=loaded,
                                  context_window=_positive(item.get('loaded_context_length')) if loaded else 0,
                                  modalities=self.KINDS.get(item.get('type'), ())))
        return loaded_first(out)


class LlamaRouter(OpenAIModels):
    """Корневой каталог роутера llama-server со статусом экземпляров."""
    name = 'llamacpp_router'
    reports_loaded = True

    def url(self, base_url):
        root = base_url.rstrip('/')
        return root.removesuffix(API_SUFFIX) + '/models'

    def parse(self, text):
        entries = _items(text, 'data')
        if any(not isinstance(item.get('status'), dict) for item in entries):
            raise ValueError('каталог llama.cpp: отсутствует статус роутера')
        statuses = {item.get('id'): item['status'].get('value') for item in entries
                    if isinstance(item.get('id'), str)}
        known = ('loaded', 'loading', 'unloaded', 'sleeping', 'unloading')
        return [dataclasses.replace(fact, loaded=statuses[fact.name] == 'loaded'
                                    if statuses[fact.name] in known else None) for fact in super().parse(text)]


class LlamaSingle(OpenAIModels):
    """Прямой llama-server: метаданные экземпляра у единственной модели."""
    name = 'llamacpp_single'
    reports_loaded = True

    def parse(self, text):
        entries = _items(text, 'data')
        if len(entries) != 1 or 'meta' not in entries[0]:
            raise ValueError('каталог llama.cpp: нет метаданных одной модели')
        meta = entries[0]['meta']
        window = _positive(meta.get('n_ctx')) if isinstance(meta, dict) else 0
        loaded = isinstance(meta, dict) if meta is None or isinstance(meta, dict) else None
        capabilities = entries[0].get('capabilities')
        legacy_vision = VISION if isinstance(capabilities, list) and 'multimodal' in capabilities else ()
        return [dataclasses.replace(fact, loaded=loaded,
                                    modalities=fact.modalities or legacy_vision,
                                    context_window=window or fact.context_window) for fact in super().parse(text)]


class GeminiModels(ModelSource):
    """Gemini `GET /models`: имя — `name` без `models/`; в список — только генерирующие (`generateContent` в
    `supportedGenerationMethods`); окно — `inputTokenLimit` (облачная модель всегда «загружена» с ним)."""
    name = 'gemini'
    items_key = 'models'
    id_key = 'name'
    PREFIX = 'models/'

    def url(self, base_url):
        return base_url.rstrip('/') + '/models'

    def parse(self, text):
        out = []
        for item in _items(text, 'models'):
            name = item.get('name')
            if not isinstance(name, str) or 'generateContent' not in (item.get('supportedGenerationMethods') or ()):
                continue
            out.append(ModelFacts(name=name[len(self.PREFIX):] if name.startswith(self.PREFIX) else name,
                                  context_window=_positive(item.get('inputTokenLimit'))))
        return out


class OllamaTags(ModelSource):
    """Ollama `GET /api/tags`: скачанные модели (`models[].name`). Окна и модальностей список не даёт (их даёт
    `POST /api/show` на каждую модель — не этот опрос)."""
    name = 'ollama_tags'
    items_key = 'models'
    id_key = 'name'

    def url(self, base_url):
        return base_url.rstrip('/') + '/api/tags'

    def parse(self, text):
        return [ModelFacts(name=item['name']) for item in _items(text, 'models') if isinstance(item.get('name'), str)]


class OllamaRunning(_LMStudio):
    name = 'ollama_running'
    path = '/api/ps'
    reports_loaded = True
    items_key = 'models'
    id_key = 'name'

    def detail_request(self, base_url, model):
        return (base_url.rstrip('/').removesuffix(API_SUFFIX) + '/api/show',
                json.dumps({'model': model.name}).encode('utf-8'))

    def details(self, model, text):
        document = json.loads(text)
        kinds = document.get('capabilities') if isinstance(document, dict) else None
        if not isinstance(kinds, list) or not kinds:
            return model
        if 'completion' not in kinds:
            return None
        return dataclasses.replace(model, modalities=VISION if 'vision' in kinds else TEXT_ONLY)

    def parse(self, text):
        return [ModelFacts(name=item['name'], loaded=True, context_window=_positive(item.get('context_length')))
                for item in _items(text, 'models') if isinstance(item.get('name'), str) and item['name']]


class CohereModels(ModelSource):
    """Cohere `GET /v1/models`: в список — только модели чата (`chat` в `endpoints`); окно — `context_length`."""
    name = 'cohere'
    items_key = 'models'
    id_key = 'name'

    def url(self, base_url):
        return base_url.rstrip('/') + '/v1/models'

    def parse(self, text):
        return [ModelFacts(name=item['name'], context_window=_positive(item.get('context_length')))
                for item in _items(text, 'models')
                if isinstance(item.get('name'), str) and 'chat' in (item.get('endpoints') or ())]


class BedrockModels(ModelSource):
    """Bedrock `ListFoundationModels` (`GET /foundation-models` на управляющем хосте `bedrock.<регион>`, не
    `bedrock-runtime`): в список — модели с текстом на выходе; модальности входа — `inputModalities` строчными."""
    name = 'bedrock'
    items_key = 'modelSummaries'
    id_key = 'modelId'

    def url(self, base_url):
        url = urlsplit(base_url.rstrip('/'))
        host = url.hostname or ''
        # Только штатные адреса AWS имеют парный управляющий хост. Шлюз обслуживает оба маршрута сам.
        if url.scheme == 'https' and url.username is None and re.fullmatch(
                r'bedrock-runtime(?:-fips)?\.[a-z0-9-]+\.(?:amazonaws\.com(?:\.cn)?|api\.aws)', host):
            control = host.replace('bedrock-runtime', 'bedrock', 1)
            url = url._replace(netloc=control if url.port is None else f'{control}:{url.port}')
        return url.geturl() + '/foundation-models'

    def parse(self, text):
        out = []
        for item in _items(text, 'modelSummaries'):
            if not isinstance(item.get('modelId'), str) or 'TEXT' not in (item.get('outputModalities') or ()):
                continue
            inference_types = item.get('inferenceTypesSupported')
            if isinstance(inference_types, list) and 'ON_DEMAND' not in inference_types:
                continue
            out.append(ModelFacts(name=item['modelId'], modalities=tuple(
                str(kind).lower() for kind in item.get('inputModalities') or ())))
        return out


SOURCES = {source.name: source for source in (OpenAIModels(), LMStudioV1(), LMStudioV0(), GeminiModels(),
                                              LlamaRouter(), LlamaSingle(), OllamaTags(), OllamaRunning(),
                                              CohereModels(), BedrockModels())}
DEFAULT_SOURCES = (OpenAIModels.name,)


def sources_of(names):
    """Источники по именам диалекта; пусто — общий OpenAI-совместимый. Неизвестное имя — ошибка конфигурации."""
    out = []
    for name in names or DEFAULT_SOURCES:
        if name not in SOURCES:
            raise ValueError(f'источник списка моделей «{name}» неизвестен (есть: {", ".join(SOURCES)})')
        out.append(SOURCES[name])
    return tuple(out)


def running_source_of(name):
    if not name:
        return None
    source, = sources_of((name,))
    if not isinstance(source, OllamaRunning):
        raise ValueError(f'источник «{name}» не поддерживает отдельный опрос запущенных моделей')
    return source
