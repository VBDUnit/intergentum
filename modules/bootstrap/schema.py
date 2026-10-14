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
#: Пределы таймаута отмены корня на конце входа (записка `design_bootstrap_and_run.md` §3.4): те же, что у ожидания
#: заказа — секунда как нижняя граница осмысленного «дать телу выйти», час как верхняя.
CANCEL_TIMEOUT_RANGE = (1, 3600)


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
class EofSettings:
    """Реакция на конец входа у корня из настроек (записка §3.4); у дочернего процесса реакция не настраивается."""
    demolish_immediately: bool = False
    finish_agent: bool = True
    cancel_tool: bool = True
    demolish_after_cancel: bool = True
    cancel_timeout: int = 10


@dataclasses.dataclass
class BootstrapSettings:
    root: RootSettings = dataclasses.field(default_factory=RootSettings)
    channel: ChannelSettings = dataclasses.field(default_factory=ChannelSettings)
    stdio: StdioSettings = dataclasses.field(default_factory=StdioSettings)
    eof: EofSettings = dataclasses.field(default_factory=EofSettings)


class RootStartError(RuntimeError):
    """Пинок `start_root_room`: корень не по форме, корневую не создать или она уже есть с другим корнем."""


def root_from(spec):
    """Корень пинка (словарь с ключами `[root]`) → `RootSettings` с проверкой; не по форме — `RootStartError`."""
    if isinstance(spec, RootSettings):
        root = spec
    elif isinstance(spec, dict):
        try:
            root = RootSettings(**{key: (dict(value) if key == 'args' else value) for key, value in spec.items()})
        except TypeError as error:
            raise RootStartError(f'корень пинка не по форме: {error}') from None
    else:
        raise RootStartError(f'корень пинка — словарь ключей [root] или None, получено {type(spec).__name__}')
    if root.kind not in ROOT_KINDS:
        raise RootStartError(f'корень пинка: kind — одно из {ROOT_KINDS}, получено {root.kind!r}')
    if root.kind == ROOT_TOOL and not root.name:
        raise RootStartError('корень пинка: name — имя тула корня при kind = "tool" (пусто)')
    return root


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
    low, high = CANCEL_TIMEOUT_RANGE
    if not low <= settings.eof.cancel_timeout <= high:
        raise ValueError(f'[eof].cancel_timeout — от {low} до {high} секунд, получено {settings.eof.cancel_timeout}')
    if settings.stdio.overflow_policy not in OVERFLOW_POLICIES:
        raise ValueError(f'[stdio].overflow_policy — одно из {OVERFLOW_POLICIES}, получено '
                         f'{settings.stdio.overflow_policy!r}')
    return settings
