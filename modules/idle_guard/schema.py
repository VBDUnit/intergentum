# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки надзора и пределы опроса."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Scan:
    period_sec: int = 10
    reconcile_rooms_per_scan: int = 1
    ignore_without_finish_task: bool = True


@dataclass(frozen=True)
class Timeout:
    mode: str = 'auto'
    fixed_first_sec: int = 300


@dataclass(frozen=True)
class Adaptive:
    coefficient: float = 3.0
    window_pairs: int = 20
    aggregate: str = 'median'
    floor_sec: int = 60
    ceiling_sec: int = 10800


@dataclass(frozen=True)
class Deadlock:
    enabled: bool = True
    max_graph_depth: int = 12
    answer_timeout_sec: int = 180
    max_probes_per_scan: int = 3
    max_open_investigations: int = 3
    max_participants: int = 24
    max_questions: int = 48
    llm_parse: bool = False


@dataclass(frozen=True)
class InferenceCheck:
    stop_after_scans: int = 30


@dataclass(frozen=True)
class Policies:
    dir: str = 'policies'
    default: str = 'default'


@dataclass(frozen=True)
class Banks:
    texts: str = 'banks/texts.toml'
    triggers: str = 'banks/triggers.toml'


@dataclass(frozen=True)
class Log:
    calibration: bool = True


@dataclass(frozen=True)
class Settings:
    scan: Scan = field(default_factory=Scan)
    timeout: Timeout = field(default_factory=Timeout)
    adaptive: Adaptive = field(default_factory=Adaptive)
    deadlock: Deadlock = field(default_factory=Deadlock)
    inference_check: InferenceCheck = field(default_factory=InferenceCheck)
    policies: Policies = field(default_factory=Policies)
    banks: Banks = field(default_factory=Banks)
    log: Log = field(default_factory=Log)


def validate(settings):
    checks = {
        'scan.period_sec': 1 <= settings.scan.period_sec <= 300,
        'scan.reconcile_rooms_per_scan': settings.scan.reconcile_rooms_per_scan > 0,
        'timeout.mode': settings.timeout.mode in ('fixed', 'adaptive', 'auto'),
        'timeout.fixed_first_sec': settings.timeout.fixed_first_sec >= 30,
        'adaptive.coefficient': 1 <= settings.adaptive.coefficient < float('inf'),
        'adaptive.window_pairs': 4 <= settings.adaptive.window_pairs <= 100,
        'adaptive.aggregate': settings.adaptive.aggregate in ('median', 'mean'),
        'adaptive.floor_sec/ceiling_sec': 1 <= settings.adaptive.floor_sec <= settings.adaptive.ceiling_sec,
        'deadlock.max_graph_depth': settings.deadlock.max_graph_depth > 0,
        'deadlock.answer_timeout_sec': settings.deadlock.answer_timeout_sec > 0,
        'deadlock.max_probes_per_scan': 1 <= settings.deadlock.max_probes_per_scan <= 20,
        'deadlock.max_open_investigations': settings.deadlock.max_open_investigations > 0,
        'deadlock.max_participants': settings.deadlock.max_participants >= 2,
        'deadlock.max_questions': settings.deadlock.max_questions > 0,
        'inference_check.stop_after_scans': settings.inference_check.stop_after_scans >= 2,
    }
    for key, valid in checks.items():
        if not valid:
            raise ValueError(f'idle_guard: недопустимое значение {key}')
    return settings
