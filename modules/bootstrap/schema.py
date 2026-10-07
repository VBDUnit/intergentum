# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля старта (бутстрап §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`)."""
import dataclasses

ROOT_TOOL = 'tool'
ROOT_AGENT = 'agent'
ROOT_KINDS = (ROOT_TOOL, ROOT_AGENT)
DROP_OLD = 'drop_old'
REFUSE_NEW = 'refuse_new'
OVERFLOW_POLICIES = (DROP_OLD, REFUSE_NEW)
#: Пределы ожидания `launch_params` (бутстрап §13: 1–3600 секунд).
LAUNCH_TIMEOUT_RANGE = (1, 3600)


@dataclasses.dataclass
class RootSettings:
    kind: str = ROOT_TOOL
    name: str = 'launch_gui'
    args: dict[str, str] = dataclasses.field(default_factory=dict)
    role: str = ''
    task: str = ''
    target_model: str = ''


@dataclasses.dataclass
class ChannelSettings:
    launch_params_timeout_sec: int = 30


@dataclasses.dataclass
class StdioSettings:
    queue_size: int = 1024
    overflow_policy: str = DROP_OLD


@dataclasses.dataclass
class BootstrapSettings:
    root: RootSettings = dataclasses.field(default_factory=RootSettings)
    channel: ChannelSettings = dataclasses.field(default_factory=ChannelSettings)
    stdio: StdioSettings = dataclasses.field(default_factory=StdioSettings)


def check(settings):
    """Диапазоны и перечни, которых не выразить аннотацией: ошибка — `ValueError` с путём до поля."""
    if settings.root.kind not in ROOT_KINDS:
        raise ValueError(f'[root].kind — одно из {ROOT_KINDS}, получено {settings.root.kind!r}')
    if settings.root.kind == ROOT_TOOL and not settings.root.name:
        raise ValueError('[root].name — имя тула корня при kind = "tool" (пусто)')
    low, high = LAUNCH_TIMEOUT_RANGE
    if not low <= settings.channel.launch_params_timeout_sec <= high:
        raise ValueError(f'[channel].launch_params_timeout_sec — от {low} до {high} секунд, получено '
                         f'{settings.channel.launch_params_timeout_sec}')
    if settings.stdio.queue_size < 1:
        raise ValueError(f'[stdio].queue_size — не меньше 1, получено {settings.stdio.queue_size}')
    if settings.stdio.overflow_policy not in OVERFLOW_POLICIES:
        raise ValueError(f'[stdio].overflow_policy — одно из {OVERFLOW_POLICIES}, получено '
                         f'{settings.stdio.overflow_policy!r}')
    return settings
