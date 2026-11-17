# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля распознавания вызовов тулов (ТЗ 2.3 §2.20) — валидирует ядро
(`kernel_get_module_settings_atomic(schema)`)."""
import dataclasses

from kernel.tools import SECRET_PLACEHOLDER

RELIABILITY_TOKEN = 'token'
RELIABILITY_TAG = 'tag'


@dataclasses.dataclass
class LocalizerSettings:
    open: str = ''
    close: list[str] = dataclasses.field(default_factory=list)
    format_hint: str = 'any'
    name_templates: list[str] = dataclasses.field(default_factory=list)
    reliability: str = RELIABILITY_TAG


@dataclasses.dataclass
class NormalizationSettings:
    """Правило нормализации «узор → колея» (арх модуля §5а): формат, не ложащийся в колею, приводится к ней перед
    разбором. Поля и их смысл — `detector/normalize.py`; новый формат — строка настроек, не код."""
    format: str = ''
    pattern: str = ''
    to: str = ''
    quote: str = ''
    bare_keys: bool = False
    pair: list[str] = dataclasses.field(default_factory=list)
    markers: list[str] = dataclasses.field(default_factory=list)
    defect: str = ''


@dataclasses.dataclass
class DetectorSettings:
    max_message_size: int = 199205
    max_steps_per_region: int = 1992050
    max_steps_per_message: int = 9920500
    max_nesting: int = 92
    max_chain_depth: int = 8
    allow_aliases: bool = True
    ask_band: float = 0.15
    #: Множители починок и сопоставления по виду дефекта (`DEFECT_KINDS` детектора) — каждый вид; умолчаний в коде нет.
    penalties: dict[str, float] = dataclasses.field(default_factory=dict)
    localizers: list[LocalizerSettings] = dataclasses.field(default_factory=list)
    normalizations: list[NormalizationSettings] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class OutcomeSettings:
    """Плоскости исходов (ТЗ §2.6): строки — отрыв от 1 к 0, буквы — похожесть от 0 к 1; разметка по умолчанию — в
    `settings.toml`, здесь пусто: без сетки модуль не грузится (`scoring/outcome.py` проверяет форму)."""
    marked: list[str] = dataclasses.field(default_factory=list)
    unmarked: list[str] = dataclasses.field(default_factory=list)
    #: Вызов по строке `tool: <известное имя>` (ТЗ контракта вызова §2.1): без буквы «И» — проверяет `main._scoring`.
    named: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class ZoneSettings:
    thinking: list[list[str]] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class RemarkSettings:
    variants: int = 95
    bank_low_water: int = 19
    debt_threshold: float = 1.0
    sample_after: int = 3


@dataclasses.dataclass
class AnswerSettings:
    author_override: str = 'tool'
    answer_meta_args: bool = True
    answer_meta_args_limit: int = 192


@dataclasses.dataclass
class RightsSettings:
    cache_size: int = 1992
    max_grants: int = 65536


@dataclasses.dataclass
class TriadSettings:
    deny_lethal_triad: bool = False


@dataclasses.dataclass
class SecretSettings:
    """Заглушка секретного аргумента — **люк переопределения** поверх реестра служебных текстов ядра (арх модуля §13;
    решение владельца 15.11, ТЗ `TZ_secret_placeholder_single_source`): единственный источник текста — константа
    ядра `SECRET_PLACEHOLDER`, её же узнаёт предикат `is_secret_placeholder`; здесь её копия как дефолт, в
    `settings.toml` ключ не указан. Переопределение обязано сохранять маркер ядра
    (`SECRET_PLACEHOLDER_MARKER`) — без него заглушку перестанут узнавать и отказ, и права, и сжатие. Языков у
    текста может быть меньше, чем банков модуля: `texts.load` берёт его цепочкой отката `pick_text` (один
    английский текст годится и русскому банку)."""
    stub_template: dict[str, str] = dataclasses.field(default_factory=lambda: dict(SECRET_PLACEHOLDER))


@dataclasses.dataclass
class GuidCheckSettings:
    enabled: bool = True


@dataclasses.dataclass
class AttachmentSettings:
    """Аргументы-вложения (арх модуля справочный блок §6 п.2): записи имени чанка путём ленточной точки, которые
    распознаватель понимает сам — префикс отрезается, дальше как голое имя."""
    allow_paths_instead_of_chunks: bool = False
    feed_point_prefixes: list[str] = dataclasses.field(
        default_factory=lambda: ['/mnt/feed/', '/mnt/temp/', '/mnt/results/'])

    def __post_init__(self):
        for prefix in self.feed_point_prefixes:
            if not isinstance(prefix, str) or not prefix.startswith('/') or not prefix.endswith('/'):
                raise ValueError(f'[attachments].feed_point_prefixes: префикс — путь с «/» в начале и в конце, '
                                 f'получено {prefix!r}')


@dataclasses.dataclass
class CatalogSettings:
    """Справочник автора прав (тулы `find_tools`, `list_assertions`): сколько строк отдаётся за раз."""
    max_found: int = 92

    def __post_init__(self):
        if not isinstance(self.max_found, int) or isinstance(self.max_found, bool) or self.max_found < 1:
            raise ValueError(f'[catalog].max_found — целое ≥ 1, получено {self.max_found!r}')


@dataclasses.dataclass
class RecognizerSettings:
    detector: DetectorSettings = dataclasses.field(default_factory=DetectorSettings)
    outcome: OutcomeSettings = dataclasses.field(default_factory=OutcomeSettings)
    zones: ZoneSettings = dataclasses.field(default_factory=ZoneSettings)
    remarks: RemarkSettings = dataclasses.field(default_factory=RemarkSettings)
    answer: AnswerSettings = dataclasses.field(default_factory=AnswerSettings)
    rights: RightsSettings = dataclasses.field(default_factory=RightsSettings)
    triad: TriadSettings = dataclasses.field(default_factory=TriadSettings)
    secrets: SecretSettings = dataclasses.field(default_factory=SecretSettings)
    guid_check: GuidCheckSettings = dataclasses.field(default_factory=GuidCheckSettings)
    attachments: AttachmentSettings = dataclasses.field(default_factory=AttachmentSettings)
    catalog: CatalogSettings = dataclasses.field(default_factory=CatalogSettings)
