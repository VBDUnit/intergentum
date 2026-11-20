# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля пересылки (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`)."""
import dataclasses


@dataclasses.dataclass
class ForwardGroupSettings:
    heading_format: str = '{name}:'


@dataclasses.dataclass
class StubSettings:
    file: str = 'banks/empty_feed_stub.toml'
    variants: int = 95


@dataclasses.dataclass
class ForwardingSettings:
    meta_whitelist: list[str] = dataclasses.field(
        default_factory=lambda: ['import', 'export', 'source', 'tool_noop', 'skill_name'])
    forward_group: ForwardGroupSettings = dataclasses.field(default_factory=ForwardGroupSettings)
    empty_feed_stub: StubSettings = dataclasses.field(default_factory=StubSettings)
