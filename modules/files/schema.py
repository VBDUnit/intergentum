# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля работы с файлами (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Заход 1: рабочая папка, лентовые точки, гейты записи и настоящих носителей, канонизация, окна чтения вложений.
Настройки виртуальных дисков, тулов, кодировок, нечёткого попадания — следующими заходами."""
import dataclasses

#: Какой ленте принадлежит точка (арх §13): вызывающая активность, её эмиттер.
POINT_ACTIVITIES = ('current', 'emitter')
#: Доступ к точке: только чтение, чтение и запись.
POINT_ACCESS = ('ro', 'rw')
#: Какие чанки точки видны файлами (по умолчанию бинарные: текст сообщения — тоже чанк, иначе гора `.txt`).
POINT_CHUNK_TYPES = ('binary', 'text', 'all')
#: Отбор сообщений точки по мете: любые / ключа нет / ключ есть.
POINT_VISIBLE_WHEN = ('any', 'absent', 'present')
#: Что делать с метой сообщения при записи в точку: ничего / снять ключ / поставить группу пересылки.
POINT_ON_WRITE = ('none', 'unset', 'set_group')


@dataclasses.dataclass
class WorkingDirSettings:
    override: str = ''
    default_name: str = 'agent_system_workspace'

    def __post_init__(self):
        if not self.default_name or '/' in self.default_name or '\\' in self.default_name:
            raise ValueError(f'[working_dir].default_name must be a plain folder name, got {self.default_name!r}')


@dataclasses.dataclass
class FeedPointSettings:
    path: str = ''
    activity: str = 'current'
    access: str = 'rw'
    chunk_types: str = 'binary'
    visible_when: str = 'any'
    visible_key: str = ''
    on_write: str = 'none'

    def __post_init__(self):
        if not self.path.startswith('/') or self.path.endswith('/') or len(self.path) < 2:
            raise ValueError(f'feed point path must be absolute without a trailing slash, got {self.path!r}')
        for field, allowed in (('activity', POINT_ACTIVITIES), ('access', POINT_ACCESS),
                               ('chunk_types', POINT_CHUNK_TYPES), ('visible_when', POINT_VISIBLE_WHEN),
                               ('on_write', POINT_ON_WRITE)):
            if getattr(self, field) not in allowed:
                raise ValueError(f'feed point {self.path}: {field} must be one of {allowed}, got {getattr(self, field)!r}')
        if self.visible_when != 'any' and not self.visible_key:
            raise ValueError(f'feed point {self.path}: visible_when={self.visible_when!r} needs visible_key')
        if self.on_write != 'none' and self.access != 'rw':
            raise ValueError(f'feed point {self.path}: on_write needs access rw')


@dataclasses.dataclass
class FeedProjectionSettings:
    default_group: str = 'Результаты'
    points: list[FeedPointSettings] = dataclasses.field(default_factory=list)

    def __post_init__(self):
        if not self.default_group:
            raise ValueError('[feed_projection].default_group must not be empty')
        paths = [point.path for point in self.points]
        if len(set(paths)) != len(paths):
            raise ValueError(f'[feed_projection].points: duplicate paths {paths}')
        for point in self.points:
            for other in paths:
                if other != point.path and other.startswith(point.path + '/'):
                    raise ValueError(f'[feed_projection].points: {other} is inside {point.path}')


@dataclasses.dataclass
class SafetySettings:
    deny_dot_write: bool = True


@dataclasses.dataclass
class RealFsSettings:
    deny_real: bool = False


@dataclasses.dataclass
class CanonizeSettings:
    # Потолок развёртки ссылок подряд (арх §8 `canonize_path`): петля ссылок гибнет на потолке.
    max_link_depth: int = 40

    def __post_init__(self):
        if not 1 <= self.max_link_depth <= 255:
            raise ValueError(f'[canonize].max_link_depth must be from 1 to 255, got {self.max_link_depth}')


@dataclasses.dataclass
class FeedIoSettings:
    # Окно чтения тела вложения: тело гиганта читается диапазонами, в ОЗУ целиком не поднимается (арх §12).
    window_bytes: int = 1048576
    # Правка вложения (дописать, заменить диапазон) собирает новое тело в памяти — потолок этого тела.
    max_edit_bytes: int = 268435456
    # Повторы правки файла лентовой точки, когда ту же ленту правят параллельно («сравнить и заменить» не сошлось):
    # каждый провал значит, что чужая правка прошла, — это не ожидание; исчерпан — «Resource temporarily unavailable».
    conflict_retries: int = 64

    def __post_init__(self):
        if not 4096 <= self.window_bytes <= 1 << 30:
            raise ValueError(f'[feed_io].window_bytes must be from 4096 to 1 GiB, got {self.window_bytes}')
        if self.max_edit_bytes < self.window_bytes:
            raise ValueError('[feed_io].max_edit_bytes must not be below window_bytes')
        if not 1 <= self.conflict_retries <= 10000:
            raise ValueError(f'[feed_io].conflict_retries must be from 1 to 10000, got {self.conflict_retries}')


@dataclasses.dataclass
class FilesSettings:
    working_dir: WorkingDirSettings = dataclasses.field(default_factory=WorkingDirSettings)
    feed_projection: FeedProjectionSettings = dataclasses.field(default_factory=FeedProjectionSettings)
    safety: SafetySettings = dataclasses.field(default_factory=SafetySettings)
    real_fs: RealFsSettings = dataclasses.field(default_factory=RealFsSettings)
    canonize: CanonizeSettings = dataclasses.field(default_factory=CanonizeSettings)
    feed_io: FeedIoSettings = dataclasses.field(default_factory=FeedIoSettings)
