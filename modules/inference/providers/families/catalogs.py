# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живой опрос моделей поставщика (арх §4.1 слой 2; ТЗ 2.2д §2): источники списка моделей и единый вид сведений.

`ModelFacts` — что поставщик сказал о модели: имя (то, по которому идёт запрос генерации), загружена ли, окно и
модальности входа. Окно — то, с которым модель **загружена**; не загружена или неизвестно — `0` (слой молчит):
предел обучения окном не считается — движок при загрузке по требованию берёт своё умолчание, и предел завысил бы окно.
Модальности — пусто, если поставщик не сказал.

Источник (`ModelSource`) — адрес относительно адреса провайдера и разбор ответа. Какие источники у поставщика и в каком
порядке — поле диалекта `models_sources` (`data/dialects.toml`; пусто — `openai`): тело акта спрашивает их по
порядку, первый ответивший даёт список. Загруженные — первыми (порядок поставщика внутри групп сохранён).
JSON здесь — чужой протокол (граница линтера `modules/inference/providers/`)."""
import dataclasses
import json

TEXT_PLAIN = 'text/plain'
MODALITY_TEXT = 'text'
MODALITY_IMAGE = 'image'
VISION = (MODALITY_TEXT, MODALITY_IMAGE)
TEXT_ONLY = (MODALITY_TEXT,)
API_SUFFIX = '/v1'


@dataclasses.dataclass(frozen=True)
class ModelFacts:
    name: str
    loaded: bool = True
    context_window: int = 0
    modalities: tuple = ()

    def as_value(self):
        """Значение на границе акта — словарь простых типов."""
        return {'name': self.name, 'loaded': self.loaded, 'context_window': self.context_window,
                'modalities': list(self.modalities)}

    @classmethod
    def of_value(cls, value):
        """Обратно из значения акта: строка — только имя, словарь — со сведениями."""
        if isinstance(value, str):
            return cls(name=value)
        window = value.get('context_window') or 0
        return cls(name=str(value['name']), loaded=bool(value.get('loaded', True)),
                   context_window=window if isinstance(window, int) and not isinstance(window, bool) else 0,
                   modalities=tuple(str(item) for item in value.get('modalities') or ()))


def _positive(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _items(text, key):
    body = json.loads(text)
    items = body.get(key) if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise ValueError(f'список моделей: нет массива «{key}»')
    return [item for item in items if isinstance(item, dict)]


def loaded_first(facts):
    return sorted(facts, key=lambda item: not item.loaded)


class ModelSource:
    name = ''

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
            out.append(ModelFacts(
                name=item['id'], context_window=_positive(item.get('context_length')) or _positive(
                    item.get('max_model_len')),
                modalities=tuple(str(kind) for kind in modalities) if isinstance(modalities, list) else ()))
        return out


class _LMStudio(ModelSource):
    path = ''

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
    SKIPPED = frozenset(('embedding', 'embeddings'))

    def parse(self, text):
        out = []
        for item in _items(text, 'models'):
            if not isinstance(item.get('key'), str) or item.get('type') in self.SKIPPED:
                continue
            instances = [entry for entry in item.get('loaded_instances') or () if isinstance(entry, dict)]
            windows = [_positive((entry.get('config') or {}).get('context_length')) for entry in instances]
            windows = [window for window in windows if window]
            capabilities = item.get('capabilities')
            vision = capabilities.get('vision') if isinstance(capabilities, dict) else None
            out.append(ModelFacts(name=item['key'], loaded=bool(instances), context_window=min(windows, default=0),
                                  modalities=() if not isinstance(vision, bool) else VISION if vision else TEXT_ONLY))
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
            loaded = item.get('state') == 'loaded'
            out.append(ModelFacts(name=item['id'], loaded=loaded,
                                  context_window=_positive(item.get('loaded_context_length')) if loaded else 0,
                                  modalities=self.KINDS.get(item.get('type'), ())))
        return loaded_first(out)


class GeminiModels(ModelSource):
    """Gemini `GET /models`: имя — `name` без `models/`; в список — только генерирующие (`generateContent` в
    `supportedGenerationMethods`); окно — `inputTokenLimit` (облачная модель всегда «загружена» с ним)."""
    name = 'gemini'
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

    def url(self, base_url):
        return base_url.rstrip('/') + '/api/tags'

    def parse(self, text):
        return [ModelFacts(name=item['name']) for item in _items(text, 'models') if isinstance(item.get('name'), str)]


class CohereModels(ModelSource):
    """Cohere `GET /v1/models`: в список — только модели чата (`chat` в `endpoints`); окно — `context_length`."""
    name = 'cohere'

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

    def url(self, base_url):
        root = base_url.rstrip('/').replace('://bedrock-runtime.', '://bedrock.', 1)
        return root + '/foundation-models'

    def parse(self, text):
        out = []
        for item in _items(text, 'modelSummaries'):
            if not isinstance(item.get('modelId'), str) or 'TEXT' not in (item.get('outputModalities') or ()):
                continue
            out.append(ModelFacts(name=item['modelId'], modalities=tuple(
                str(kind).lower() for kind in item.get('inputModalities') or ())))
        return out


SOURCES = {source.name: source for source in (OpenAIModels(), LMStudioV1(), LMStudioV0(), GeminiModels(),
                                              OllamaTags(), CohereModels(), BedrockModels())}
DEFAULT_SOURCES = (OpenAIModels.name,)


def sources_of(names):
    """Источники по именам диалекта; пусто — общий OpenAI-совместимый. Неизвестное имя — ошибка конфигурации."""
    out = []
    for name in names or DEFAULT_SOURCES:
        if name not in SOURCES:
            raise ValueError(f'источник списка моделей «{name}» неизвестен (есть: {", ".join(SOURCES)})')
        out.append(SOURCES[name])
    return tuple(out)
