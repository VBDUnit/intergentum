# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля архивов (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Защита входа — в библиотеке. Настройки модуля задают объём ответов, размер пачки дисковой распаковки и умолчания."""
import dataclasses


@dataclasses.dataclass
class ListSettings:
    max_members_in_answer: int = 200


@dataclasses.dataclass
class ExtractSettings:
    max_chunks_per_call: int = 50
    default_overwrite: str = 'false'
    disk_batch_size: int = 16

    def __post_init__(self):
        if self.disk_batch_size < 1:
            raise ValueError('archives setting extract.disk_batch_size must be at least 1')


@dataclasses.dataclass
class CreateSettings:
    default_format: str = 'zip'
    default_method: str = 'deflate'
    default_level: int = 6
    max_snapshot_bytes: int = 64 << 20

    def __post_init__(self):
        if type(self.max_snapshot_bytes) is not int or self.max_snapshot_bytes < 0:
            raise ValueError('archives setting create.max_snapshot_bytes must be a nonnegative integer')


@dataclasses.dataclass
class ProgressSettings:
    min_seconds: int = 5

    def __post_init__(self):
        if self.min_seconds < 1:
            raise ValueError('archives setting progress.min_seconds must be at least 1')


@dataclasses.dataclass
class TokensSettings:
    # Архив уходит модели плашкой (арх §6): цена в контексте — плашка, не содержимое.
    stub_tokens: int = 40


@dataclasses.dataclass
class ArchivesSettings:
    list: ListSettings = dataclasses.field(default_factory=ListSettings)
    extract: ExtractSettings = dataclasses.field(default_factory=ExtractSettings)
    create: CreateSettings = dataclasses.field(default_factory=CreateSettings)
    progress: ProgressSettings = dataclasses.field(default_factory=ProgressSettings)
    tokens: TokensSettings = dataclasses.field(default_factory=TokensSettings)
