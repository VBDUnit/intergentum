# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отчёт сжатия (арх справки §5 `CompressionReport`): успех или провал, метрики до и после, счётчики фаз, нештатные
ситуации, длительность и эффективный состав — чем именно жали. Публичные функции отдают его словарём (`as_value`):
вызывающему модулю — значения, а не объекты чужого модуля."""
import dataclasses

DONE = 'done'                       # цели достигнуты (в том числе сразу — сжимать было нечего)
PHASES_EXHAUSTED = 'phases_exhausted'   # фазы кончились, цели не достигнуты — сжатие провалено
FAILED = 'fail_policy'              # нештатная ситуация с инструкцией «завершить с ошибкой»


@dataclasses.dataclass
class PhaseStat:
    name: str
    iterations: int = 0
    useless: int = 0
    outcome: str = ''               # done | failed (лимит бесполезных) | exhausted (лимит итераций) | skipped


@dataclasses.dataclass
class CompressionReport:
    policy: str | None
    composition: tuple = ()
    outcome: str = ''
    reason: str = ''
    metrics_before: tuple = ()      # (имя цели, значение, целевое)
    metrics_after: tuple = ()
    phases: list = dataclasses.field(default_factory=list)
    missing: list = dataclasses.field(default_factory=list)          # (что, имя, где, исход)
    effector_errors: list = dataclasses.field(default_factory=list)  # (эффектор, где, текст)
    messages_in: int = 0
    messages_out: int = 0
    excluded: int = 0
    duration: float = 0.0

    @property
    def success(self):
        return self.outcome == DONE

    def as_value(self):
        """Словарь значений (078-совместимый): для вызывающего модуля и GUI."""
        return {
            'success': self.success, 'outcome': self.outcome, 'reason': self.reason, 'policy': self.policy,
            'composition': [{'source': item.source, 'file': item.name, 'actions_by_phase': list(item.actions_by_phase),
                             'targets': item.targets} for item in self.composition],
            'metrics_before': [list(item) for item in self.metrics_before],
            'metrics_after': [list(item) for item in self.metrics_after],
            'phases': [dataclasses.asdict(phase) for phase in self.phases],
            'missing': [list(item) for item in self.missing],
            'effector_errors': [list(item) for item in self.effector_errors],
            'messages_in': self.messages_in, 'messages_out': self.messages_out, 'excluded': self.excluded,
            'duration': self.duration,
        }
