# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля инференса (арх §13; ТЗ 2.2 §4) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).
Провайдеры — словарь «имя → секция»; карточки моделей — «имя модели → оверрайд»; `extra` и `sampling` провайдера —
словари семейства (у дамми — сценарий), модуль их не типизирует."""
import dataclasses
import typing


@dataclasses.dataclass
class ProviderSettings:
    family: str = 'OPENAI_CHAT'
    dialect: str = 'generic'
    placement: str = 'local'
    base_url: str = ''
    token: str = ''
    enabled: bool = True
    advertise: bool = True
    models: list[str] = dataclasses.field(default_factory=lambda: ['*'])
    default_model: str = ''
    streaming: bool = True
    economy: int | None = None
    #: Сколько генераций разом к провайдеру (решение владельца 10.11): `0` — без предела; не задано — по размещению
    #: (`providers/manager.py::PARALLEL_BY_PLACEMENT`).
    max_parallel: int | None = None
    sampling: dict[str, typing.Any] = dataclasses.field(default_factory=dict)
    extra: dict[str, typing.Any] = dataclasses.field(default_factory=dict)
    #: Пер-провайдерная политика мультимодальности оператора (арх §7.3, уровень 1): секции по именам политик
    #: (`conversion` — список правил); правила разбирает модуль (`conversion/rules.py`).
    multimodal: dict[str, typing.Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class ModelSettings:
    context_window: int = 0
    max_output: int = 0
    tools_placement: str = ''
    continuation_style: str = ''
    #: Рекомендованная выборка — запись оператора про модель (слой выше карточки, арх §7.1а).
    sampling: dict[str, float] = dataclasses.field(default_factory=dict)
    #: Модальности входа (арх справочный §4.1); пусто — консервативное умолчание «только текст».
    modalities: list[str] = dataclasses.field(default_factory=list)
    #: Разделы пределов контента по модальностям (`limits.image` …) — непрозрачные словари для эффекторов (§7.3).
    limits: dict[str, typing.Any] = dataclasses.field(default_factory=dict)
    #: Цены модели (за 1 млн токенов; `currency`, `date`) — запись оператора выше карточки: цены устаревают.
    prices: dict[str, typing.Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class GenerationSettings:
    chunk_tokens: int = 9
    connect_timeout_sec: int = 19
    read_timeout_sec: int = 95
    retry_max: int = 5
    retry_backoff_sec: float = 1.9
    retry_policy: str = 'same'
    continuation_fallback: str = 'error'
    half_answer_on_retry: str = 'drop'
    cooling_sec: int = 190
    watchdog_timeout_sec: float = 92
    watchdog_period_sec: float = 5
    watchdog_pause_grace_sec: float = 19
    pause_queue_cap_mb: float = 92


@dataclasses.dataclass
class TransportSettings:
    step_margin_sec: float = 9
    max_body_mb: float = 64
    error_body_bytes: int = 0x1992

    def options(self):
        """Числа транспорта для опций актов: тело акта настроек не читает (навык `acts` §3 п.1)."""
        return {'step_margin': float(self.step_margin_sec), 'max_body': int(self.max_body_mb * 1024 * 1024),
                'error_body': int(self.error_body_bytes)}


@dataclasses.dataclass
class SamplingSettings:
    local_temperature: float = 1.0
    local_top_k: int = 20
    delta_decay: float = 0.8
    delta_snap: float = 0.05

    @property
    def local_defaults(self):
        return {'temperature': self.local_temperature, 'top_k': self.local_top_k}


@dataclasses.dataclass
class RenderSettings:
    agent_identity: dict[str, str] = dataclasses.field(default_factory=lambda: {
        'ru': 'Ты агент {id}.', 'en': 'You are agent {id}.'})
    #: По языку системы (`kernel_language`; ТЗ контракта вызова §3.5) — словарь «язык → шаблон».
    tool_result_prefix: dict[str, str] = dataclasses.field(default_factory=lambda: {
        'ru': '[результат тула {tool}{args}]', 'en': '[result of tool {tool}{args}]'})
    tool_unavailable: dict[str, str] = dataclasses.field(default_factory=lambda: {
        'ru': '[тул {tool} недоступен]', 'en': '[tool {tool} is unavailable]'})
    #: Подпись отправителя реплики собеседника (ТЗ контракта вызова §3.1), по языку системы.
    from_line: dict[str, str] = dataclasses.field(default_factory=lambda: {'ru': 'От: {sender}', 'en': 'From: {sender}'})
    #: Метки говорящего «плоско» (ТЗ «Порядок 04.11» §6): кусок впереди кусков сообщения у `inference_flat_chunks`.
    flat_you: dict[str, str] = dataclasses.field(default_factory=lambda: {'ru': '[ты]', 'en': '[you]'})
    flat_user: dict[str, str] = dataclasses.field(default_factory=lambda: {'ru': '[пользователь]', 'en': '[user]'})
    flat_tool: dict[str, str] = dataclasses.field(default_factory=lambda: {
        'ru': '[результат тула {tool}]', 'en': '[result of tool {tool}]'})
    flat_other: dict[str, str] = dataclasses.field(default_factory=lambda: {'ru': '[{sender}]', 'en': '[{sender}]'})
    tool_names_batch: str = 'More tools are available: {names}. Full descriptions — the unpacking tool.'
    continuation_instruction: str = ('Your previous answer was cut off. Continue it exactly from where it stopped, '
                                     'without repeating anything. The answer so far:\n\n{answer}')
    inline_data_instruction: str = (
        'You can work with files on disk and immutable attachments in messages. They are independent. '
        'You can reuse an attachment from your feed even if it has no copy on disk. '
        'To pass an attachment, copy its full attach_ reference including the extension. '
        'Use a file path for a path argument.')
    preserved_attachments: dict[str, str] = dataclasses.field(default_factory=lambda: {
        'ru': 'Сохранённые при сжатии оригиналы вложений доступны по указанным ID.',
        'en': 'Original attachments preserved during context compression can be selected by their displayed IDs.',
    })
    tools_heading: str = 'Available tools:'
    tools_call_format: str = ('To call a tool, write the call by itself in your answer, exactly in this form: the line '
                              '`tool: <name>`, then one line `<argument>: <value>` per argument; a value of several '
                              'lines goes after `|-`, its lines indented by two spaces. Example:\n\n{example}\n\nNo '
                              'tags and no JSON around the call.')
    converted_note: str = ('[Attention: this content was converted from its original format ({source}) to a supported '
                           'one ({target}).]')


@dataclasses.dataclass
class ThinkingSettings:
    history: str = 'drop'
    tags: list[str] = dataclasses.field(default_factory=lambda: ['think'])


@dataclasses.dataclass
class KnowledgeSettings:
    models_ttl_sec: float = 905
    models_failure_ttl_sec: float = 19
    #: Пользовательские файлы карточек моделей (абсолютные пути) — стоят раньше встроенной базы (арх §4.1).
    card_files: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class MetricsSettings:
    averager_count: int = 128
    speed_samples: int = 1024
    speed_window_samples: int = 64
    speed_flush_sec: float = 0.25
    economy_default_cloud: int = 1
    economy_default_local: int = 0

    def __post_init__(self):
        if self.speed_samples < 1:
            raise ValueError('[metrics].speed_samples: нужен размер кольца не меньше 1')
        if self.speed_window_samples < 1:
            raise ValueError('[metrics].speed_window_samples: размер видимого окна должен быть не меньше 1')
        if not 0 < self.speed_flush_sec < float('inf'):
            raise ValueError('[metrics].speed_flush_sec: интервал записи должен быть положительным и конечным')


@dataclasses.dataclass
class AgentTemplates:
    """Шаблоны прозы регулировок и справки одного языка (концепт «Индивидуальные настройки агента»)."""
    provider: str = ''
    target_model: str = ''
    max_tokens_per_answer: str = ''
    sampling: str = ''
    sampling_delta: str = ''
    logit_bias: str = ''
    logit_bias_mode: str = ''
    economy: list[str] = dataclasses.field(default_factory=list)
    self_info: str = ''


@dataclasses.dataclass
class AgentsSettings:
    imprint_on_birth: bool = False
    tell_self: bool = False
    templates: dict[str, AgentTemplates] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class PolicySettings:
    """Глобальная политика конвертации оператора (арх §7.3 уровень 2, §13 `[multimodal.policy]`)."""
    extensible: bool = True
    max_passes: int = 4
    cache_entries: int = 0x1992
    conversion: list[dict[str, typing.Any]] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class MultimodalSettings:
    policy: PolicySettings = dataclasses.field(default_factory=PolicySettings)


@dataclasses.dataclass
class InferenceSettings:
    default_provider: str = ''
    providers: dict[str, ProviderSettings] = dataclasses.field(default_factory=dict)
    models: dict[str, ModelSettings] = dataclasses.field(default_factory=dict)
    generation: GenerationSettings = dataclasses.field(default_factory=GenerationSettings)
    transport: TransportSettings = dataclasses.field(default_factory=TransportSettings)
    agents: AgentsSettings = dataclasses.field(default_factory=AgentsSettings)
    render: RenderSettings = dataclasses.field(default_factory=RenderSettings)
    thinking: ThinkingSettings = dataclasses.field(default_factory=ThinkingSettings)
    metrics: MetricsSettings = dataclasses.field(default_factory=MetricsSettings)
    knowledge: KnowledgeSettings = dataclasses.field(default_factory=KnowledgeSettings)
    sampling: SamplingSettings = dataclasses.field(default_factory=SamplingSettings)
    multimodal: MultimodalSettings = dataclasses.field(default_factory=MultimodalSettings)
