# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля ролей (ТЗ 2.5 §2.12) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`);
допустимые значения выбора — здесь же, их проверяет `init`."""
import dataclasses

MISSING_KEEP = 'keep'
MISSING_ERROR = 'error'
MISSING_POLICIES = (MISSING_KEEP, MISSING_ERROR)


@dataclasses.dataclass
class ScanSettings:
    include_working_dir: bool = False


@dataclasses.dataclass
class SearchSettings:
    max_results: int = 20


@dataclasses.dataclass
class InterroomSettings:
    reply_timeout_sec: int = 30


@dataclasses.dataclass
class GroupingSettings:
    token_budget: int = 9050


@dataclasses.dataclass
class LodSettings:
    budget_fraction: float = 0.75


@dataclasses.dataclass
class TabooSettings:
    auto_external: bool = False
    deny_lethal_triad: bool = False


@dataclasses.dataclass
class DescriptionsSettings:
    inference_language: str = 'en'
    #: Напоминание о секретных аргументах, которое модуль дописывает в описание права (концепт «Секретные аргументы
    #: тулов»; ТЗ `TZ_secret_placeholder_single_source`, решение владельца 15.11). Пустая строка — дописки нет.
    secret_notice: str = ('Secret arguments reach the tool intact, but the feed shows a placeholder in place of the '
                          'value: keep the real value yourself and send it again on every call.')


@dataclasses.dataclass
class RenderSettings:
    missing_policy: str = MISSING_KEEP


@dataclasses.dataclass
class GrantsChangedSettings:
    markers: list[str] = dataclasses.field(default_factory=lambda: ['type=tool', 'type=who_can_launch_tools',
                                                                    'extended_tool'])


@dataclasses.dataclass
class RolesSettings:
    scan: ScanSettings = dataclasses.field(default_factory=ScanSettings)
    search: SearchSettings = dataclasses.field(default_factory=SearchSettings)
    interroom: InterroomSettings = dataclasses.field(default_factory=InterroomSettings)
    grouping: GroupingSettings = dataclasses.field(default_factory=GroupingSettings)
    lod: LodSettings = dataclasses.field(default_factory=LodSettings)
    taboo: TabooSettings = dataclasses.field(default_factory=TabooSettings)
    descriptions: DescriptionsSettings = dataclasses.field(default_factory=DescriptionsSettings)
    render: RenderSettings = dataclasses.field(default_factory=RenderSettings)
    grants_changed: GrantsChangedSettings = dataclasses.field(default_factory=GrantsChangedSettings)
