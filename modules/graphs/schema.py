# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля графов (ТЗ graphs §6): датаклассы для валидатора ядра и пределы."""
import dataclasses


@dataclasses.dataclass
class Limits:
    max_nodes_per_graph: int = 64
    max_links_per_graph: int = 256
    node_letters_per_minute: int = 60
    max_script_output_chars: int = 16000
    max_description_chars: int = 2000
    max_graph_chars: int = 65536


@dataclasses.dataclass
class GraphsSettings:
    limits: Limits = dataclasses.field(default_factory=Limits)
    allow_indefinite_agent_wait: bool = False


def check(settings):
    """Пределы: вне — `ValueError` (модуль не загружается, причина названа)."""
    for name in ('max_nodes_per_graph', 'max_links_per_graph', 'node_letters_per_minute', 'max_script_output_chars',
                 'max_description_chars', 'max_graph_chars'):
        if getattr(settings.limits, name) < 1:
            raise ValueError(f'[limits].{name} — не меньше 1, получено {getattr(settings.limits, name)}')
    return settings
