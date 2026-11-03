# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля скачивания (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`); физику
чисел проверяет `check`. `#@ default` в `settings.toml` обязан совпадать с умолчаниями ниже."""
import dataclasses

#: Политики замены существующего файла (арх §7 `download`).
REPLACE_POLICIES = ('skip', 'overwrite', 'if_newer', 'if_differs')
#: Значения аргумента `compress` у `download_inline` (решение владельца 03.11, ТЗ §2.3).
COMPRESS_MODES = ('false', 'only_local', 'true')


@dataclasses.dataclass
class TimeoutsSettings:
    connect_s: int = 30
    packet_timeout_s: int = 15


@dataclasses.dataclass
class ProgressSettings:
    min_percent: int = 1
    min_seconds: int = 5


@dataclasses.dataclass
class InlineSettings:
    flush_bytes: int = 262144
    flush_seconds: int = 2
    max_bytes_no_compress: int = 16384
    # 30 МиБ — канон арх §13.
    max_bytes: int = 31457280
    compress: str = 'true'
    text_types: list[str] = dataclasses.field(
        default_factory=lambda: ['text/*', '*json*', '*xml*', '*javascript*'])


@dataclasses.dataclass
class LimitsSettings:
    url_max_chars: int = 4096
    path_max_chars: int = 4096


@dataclasses.dataclass
class BehaviorSettings:
    replace_policy: str = 'if_differs'
    zero_size_ok: bool = False
    default_file_name: str = 'download'


@dataclasses.dataclass
class HttpSettings:
    max_redirects: int = 5
    user_agent: str = 'Mozilla/5.0 (compatible; download/1.0)'


@dataclasses.dataclass
class FileSettings:
    write_buffer_bytes: int = 1048576


@dataclasses.dataclass
class DownloadSettings:
    timeouts: TimeoutsSettings = dataclasses.field(default_factory=TimeoutsSettings)
    progress: ProgressSettings = dataclasses.field(default_factory=ProgressSettings)
    inline: InlineSettings = dataclasses.field(default_factory=InlineSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    behavior: BehaviorSettings = dataclasses.field(default_factory=BehaviorSettings)
    http: HttpSettings = dataclasses.field(default_factory=HttpSettings)
    file: FileSettings = dataclasses.field(default_factory=FileSettings)


def _at_least(name, value, low):
    if value < low:
        raise ValueError(f'download setting {name} must be at least {low}, got {value}')


def check(settings):
    """Физика чисел по диапазонам арх §13; иначе — ошибка загрузки с именем ключа."""
    _at_least('timeouts.connect_s', settings.timeouts.connect_s, 1)
    _at_least('timeouts.packet_timeout_s', settings.timeouts.packet_timeout_s, 1)
    if not 1 <= settings.progress.min_percent <= 100:
        raise ValueError(f'download setting progress.min_percent must be 1..100, got {settings.progress.min_percent}')
    _at_least('progress.min_seconds', settings.progress.min_seconds, 1)
    # 4096 — страница памяти: буфер меньше страницы дописывания не укрупняет (арх §13).
    _at_least('inline.flush_bytes', settings.inline.flush_bytes, 4096)
    _at_least('inline.flush_seconds', settings.inline.flush_seconds, 1)
    _at_least('inline.max_bytes_no_compress', settings.inline.max_bytes_no_compress, 1024)
    _at_least('inline.max_bytes', settings.inline.max_bytes, 1024)
    _at_least('limits.url_max_chars', settings.limits.url_max_chars, 16)
    _at_least('limits.path_max_chars', settings.limits.path_max_chars, 16)
    _at_least('http.max_redirects', settings.http.max_redirects, 0)
    _at_least('file.write_buffer_bytes', settings.file.write_buffer_bytes, 4096)
    if settings.inline.compress not in COMPRESS_MODES:
        raise ValueError(f'download setting inline.compress must be one of {COMPRESS_MODES}, '
                         f'got {settings.inline.compress!r}')
    if settings.behavior.replace_policy not in REPLACE_POLICIES:
        raise ValueError(f'download setting behavior.replace_policy must be one of {REPLACE_POLICIES}, '
                         f'got {settings.behavior.replace_policy!r}')
    if not settings.behavior.default_file_name.strip():
        raise ValueError('download setting behavior.default_file_name must not be empty')
    return settings
