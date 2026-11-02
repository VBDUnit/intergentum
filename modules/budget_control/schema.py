# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля контроля бюджетов (арх §13; ТЗ фазы 3 §5–§6) — валидирует ядро."""
import dataclasses

#: Натуральные виды (арх, справочный блок §2) и сводный `tokens` = новые входные + выход + рассуждения.
NATURAL_KINDS = ('tokens', 'tokens_full', 'tokens_hidden', 'tokens_out', 'tokens_reasoning', 'time_wall',
                 'generations', 'interruptions', 'cpu_integral', 'gpu_integral', 'ssd_read_integral',
                 'ssd_write_integral')
#: Складываемые между провайдерами натуральные (голая статья легальна): время и штуки — да, токены — нет (валюты
#: провайдеров не смешиваются, концепт).
ADDITIVE_KINDS = ('time_wall', 'generations', 'interruptions')


@dataclasses.dataclass
class MetricsSettings:
    enabled: bool = True
    hardware_integrals: bool = False
    kinds: dict[str, bool] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class DerivedSettings:
    enabled: bool = False
    unit: str = ''
    #: Хранимое целое = значение × scale (счётчики меты — целые: атомарный инкремент).
    scale: int = 1000000
    additive: bool = True
    #: Размещения провайдеров, к которым величина применяется (`cloud`, `local`, …); пусто — ко всем.
    placement: list[str] = dataclasses.field(default_factory=list)
    formula: str = 'linear'                       # linear | portion
    #: Цена `per` единиц натурального вида (linear): вид → цена.
    rates: dict[str, float] = dataclasses.field(default_factory=dict)
    per: int = 1000000
    #: Порционная: «не купить 1000001 токен — либо лям, либо два» — ceil(вход / portion_size) × portion_price.
    portion_kind: str = 'tokens'
    portion_size: int = 0
    portion_price: float = 0.0
    #: Прайс на провайдера по имени — перекрывает `rates`.
    providers: dict[str, dict[str, float]] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class ViewSettings:
    enabled: bool = False
    unit: str = ''
    #: Счётчик-источник (натуральный вид или производная) → множитель; значение — Σ множитель × величина.
    inputs: dict[str, float] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class SnapshotSettings:
    enabled: bool = True
    period: int = 86400
    max_files: int = 365
    on_reset: bool = True
    folder: str = 'budget'


@dataclasses.dataclass
class RemindersSettings:
    enabled: bool = True
    #: Точки кривой (безнадёжность, вероятность вставки), монотонная интерполяция.
    probability_curve: list[list[float]] = dataclasses.field(default_factory=list)
    #: Веса групп слабые / средние / сильные по безнадёжности — точки (x, вес).
    weak_curve: list[list[float]] = dataclasses.field(default_factory=list)
    medium_curve: list[list[float]] = dataclasses.field(default_factory=list)
    strong_curve: list[list[float]] = dataclasses.field(default_factory=list)
    banks_path: str = 'banks/reminders_en.toml'
    variants_per_template: int = 3


@dataclasses.dataclass
class ProviderPolicySettings:
    enabled: bool = False
    #: Порог безнадёжности (текстом, «0.9») → имя провайдера по умолчанию для новорождённых.
    mapping: dict[str, str] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class FinishSettings:
    polite_threshold: float = 0.0                 # 0 — выключено
    polite_message: str = ''
    hard_threshold: float = 0.0
    hard_message: str = ''


@dataclasses.dataclass
class ResetSettings:
    default_through: bool = False
    tick_period: int = 30


@dataclasses.dataclass
class DefaultsSettings:
    root_budget_usd: float = 0.0


@dataclasses.dataclass
class BudgetSettings:
    metrics: MetricsSettings = dataclasses.field(default_factory=MetricsSettings)
    derived: dict[str, DerivedSettings] = dataclasses.field(default_factory=dict)
    views: dict[str, ViewSettings] = dataclasses.field(default_factory=dict)
    snapshots: SnapshotSettings = dataclasses.field(default_factory=SnapshotSettings)
    reminders: RemindersSettings = dataclasses.field(default_factory=RemindersSettings)
    provider: ProviderPolicySettings = dataclasses.field(default_factory=ProviderPolicySettings)
    finish: FinishSettings = dataclasses.field(default_factory=FinishSettings)
    reset: ResetSettings = dataclasses.field(default_factory=ResetSettings)
    defaults: DefaultsSettings = dataclasses.field(default_factory=DefaultsSettings)
