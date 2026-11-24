# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля (ТЗ `TZ_module_recorder` §12): датаклассы для валидатора ядра и пределы."""
import dataclasses

DEFAULT_ACTS = ('fs.file.read', 'fs.file.read_async', 'fs.file.write', 'fs.file.write_async', 'fs.file.append',
                'fs.file.append_async', 'fs.binary.read', 'fs.binary.read_async', 'fs.binary.write',
                'fs.binary.write_async', 'fs.binary.append', 'fs.binary.append_async', 'fs.binary.patch',
                'fs.binary.patch_async', 'fs.binary.stream_read.begin', 'fs.binary.stream_write.begin',
                'fs.file.session.open', 'fs.file.session.open_async')


@dataclasses.dataclass
class Record:
    fps: float = 10.0
    i_every_frames: int = 300
    # Запись с порога (арх «стартует функцией или настройкой»): начинается сама на «все модули загружены», как только
    # известно хранилище, — для прогонов без человека и окна.
    autostart: bool = False


@dataclasses.dataclass
class Storage:
    fallback_dir: str = ''


@dataclasses.dataclass
class Playback:
    max_response_bytes: int = 4194304
    max_body_window_bytes: int = 4194304
    freeze_graph_while_scrubbing: bool = True
    position_cache_entries: int = 256
    position_cache_bytes: int = 128 * 1024 ** 2


@dataclasses.dataclass
class Breakpoints:
    default_acts: list[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_ACTS))
    time_poll_seconds: float = 1.0


@dataclasses.dataclass
class Menu:
    debug_menu: bool = True


@dataclasses.dataclass
class Pack:
    preset: int = 6
    compress_instant: bool = True


@dataclasses.dataclass
class Debug:
    assertions_dump: bool = False
    assertions_dump_path: str = 'assertions.md'


@dataclasses.dataclass
class RecorderSettings:
    record: Record = dataclasses.field(default_factory=Record)
    storage: Storage = dataclasses.field(default_factory=Storage)
    playback: Playback = dataclasses.field(default_factory=Playback)
    breakpoints: Breakpoints = dataclasses.field(default_factory=Breakpoints)
    menu: Menu = dataclasses.field(default_factory=Menu)
    pack: Pack = dataclasses.field(default_factory=Pack)
    debug: Debug = dataclasses.field(default_factory=Debug)


def check(settings):
    """Пределы: вне — `ValueError` (модуль не загружается, причина названа)."""
    if not 0.1 <= settings.record.fps <= 100:
        raise ValueError(f'[record].fps — 0.1…100, получено {settings.record.fps}')
    if settings.record.i_every_frames < 1:
        raise ValueError(f'[record].i_every_frames — не меньше 1, получено {settings.record.i_every_frames}')
    for name in ('max_response_bytes', 'max_body_window_bytes'):
        if getattr(settings.playback, name) < 1024:
            raise ValueError(f'[playback].{name} — не меньше 1024, получено {getattr(settings.playback, name)}')
    for name in ('position_cache_entries', 'position_cache_bytes'):
        if getattr(settings.playback, name) < 0:
            raise ValueError(f'[playback].{name} — не меньше 0, получено {getattr(settings.playback, name)}')
    if not 0.05 <= settings.breakpoints.time_poll_seconds <= 60:
        raise ValueError(f'[breakpoints].time_poll_seconds — 0.05…60, получено '
                         f'{settings.breakpoints.time_poll_seconds}')
    if not 0 <= settings.pack.preset <= 9:
        raise ValueError(f'[pack].preset — 0…9, получено {settings.pack.preset}')
    if not settings.debug.assertions_dump_path.strip():
        raise ValueError('[debug].assertions_dump_path — непустой путь')
    return settings
