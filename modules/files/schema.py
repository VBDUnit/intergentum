# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля работы с файлами (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Заход 1: рабочая папка, лентовые точки, гейты записи и настоящих носителей, канонизация, окна чтения вложений.
Заход 2: тулы (`[tools]`), кодировки (`[encoding]`), бинарные тулы (`[binary]`), нечёткое попадание (`[fuzzy]`).
Заход 3: виртуальные диски (`[vdisks]`). Настройки файловых событий — следующим заходом."""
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
    default_name: str = 'Intergentum'
    seed: bool = True
    seed_default_language: str = 'en'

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
class WriteSettings:
    # Недостающие папки пути при записи (ТЗ `TZ_files_one_door.md` §3): решает обёртка затеняющего акта, создаёт тело.
    create_parents: bool = True


@dataclasses.dataclass
class RealFsSettings:
    deny_real: bool = False
    # Запрет путей с регистровыми двойниками (`Foo` и `foo` в одной папке, арх §13): тулы и `path.inside`.
    deny_case_twins: bool = True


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


#: Алгоритмы хеша `calculate_file_hash` (арх §7): имена `hashlib` плюс `crc32` (`zlib`).
HASH_ALGORITHMS = ('md5', 'sha1', 'sha256', 'sha512', 'blake2b', 'crc32')
#: Переводы строк новых файлов (арх §13 `[encoding].newline_new`): как у ОС, LF, CRLF.
NEWLINES = ('os', 'lf', 'crlf')


def _range(section, name, value, low, high):
    if not low <= value <= high:
        raise ValueError(f'[{section}].{name} must be from {low} to {high}, got {value}')


@dataclasses.dataclass
class ToolsSettings:
    # Умолчания аргументов тулов (арх §13): лимиты чтения, листингов и поиска; дефолт кладётся в регистрацию тула.
    read_max_len: int = 10000
    # Auto: текст целиком поднимается только в пределах этого порога исходных байтов; иначе — вложение.
    read_auto_text_max_size: int = 32768
    read_line_numbers: bool = True
    # Потолок файла для операций над текстом целиком (строки, разделы markdown, правки), байты; больше — read_file_part.
    text_max_size: int = 33554432
    tree_max_entries: int = 2000
    # Глубина list_dir по умолчанию: один уровень (ТЗ «Порядок 04.11» §1).
    list_depth: int = 1
    list_debug: bool = False
    max_files_per_folder: int = 128
    max_folders_per_folder: int = 128
    sealed_max_files_per_folder: int = 10
    sealed_max_folders_per_folder: int = 10
    get_markdown_toc_level: int = 5
    list_filter: str = '*'
    search_content_ext: str = '*text'
    search_content_max_size: int = 524288
    search_max_depth: int = 16
    search_max_scan_names: int = 128000
    search_max_scan_content: int = 8000
    search_max_seconds: int = 30
    search_max_results: int = 1
    search_content_max_results: int = 50
    edit_snippet_lines: int = 3
    patch_fuzz: int = 2

    def __post_init__(self):
        for name, low, high in (('read_max_len', 100, 10 ** 7), ('tree_max_entries', 10, 10 ** 6), ('list_depth', 1, 64),
                                ('get_markdown_toc_level', 1, 6), ('search_max_depth', 1, 64),
                                ('search_max_seconds', 1, 3600), ('edit_snippet_lines', 0, 20), ('patch_fuzz', 0, 3)):
            _range('tools', name, getattr(self, name), low, high)
        for name in ('text_max_size', 'read_auto_text_max_size', 'search_content_max_size', 'search_max_scan_names', 'search_max_scan_content',
                     'search_max_results', 'search_content_max_results', 'max_files_per_folder',
                     'max_folders_per_folder', 'sealed_max_files_per_folder', 'sealed_max_folders_per_folder'):
            if getattr(self, name) < 1:
                raise ValueError(f'[tools].{name} must be at least 1, got {getattr(self, name)}')
        if not self.list_filter:
            raise ValueError('[tools].list_filter must not be empty')


@dataclasses.dataclass
class EncodingSettings:
    # Канон кодировок (арх §7, v26.14): детект при чтении, правке, перезаписи, дописывании; новые файлы.
    auto_detect_read: bool = True
    auto_detect_modify: bool = True
    auto_detect_overwrite: bool = True
    auto_detect_append: bool = True
    write_new: str = 'utf8'
    newline_new: str = 'os'
    sample_size: int = 2048

    def __post_init__(self):
        if not self.write_new:
            raise ValueError('[encoding].write_new must not be empty')
        if self.newline_new not in NEWLINES:
            raise ValueError(f'[encoding].newline_new must be one of {NEWLINES}, got {self.newline_new!r}')
        _range('encoding', 'sample_size', self.sample_size, 256, 8192)


@dataclasses.dataclass
class BinarySettings:
    # Потолок файла в памяти, байты: синхронное чтение настоящего файла в чанк (асинхронное — без потолка: тело поднимает
    # ядро) и пересборка при правке с изменением длины (`edit_binary_file`).
    max_size: int = 134217728
    # Сколько первых байт смотреть, решая «текст или бинарь» (тип файла — по шапке самого чанка, `block_header_size`).
    probe_size: int = 512
    hash_default: str = 'sha256'
    search_max_hits: int = 1

    def __post_init__(self):
        if self.max_size < 1:
            raise ValueError(f'[binary].max_size must be at least 1, got {self.max_size}')
        _range('binary', 'probe_size', self.probe_size, 16, 65536)
        if self.hash_default not in HASH_ALGORITHMS:
            raise ValueError(f'[binary].hash_default must be one of {HASH_ALGORITHMS}, got {self.hash_default!r}')
        if self.search_max_hits < 1:
            raise ValueError(f'[binary].search_max_hits must be at least 1, got {self.search_max_hits}')


@dataclasses.dataclass
class FuzzySettings:
    # Нечёткое попадание (арх §7): порог сходства, запас однозначности, сколько похожих показать в ошибке.
    threshold: float = 0.85
    margin: float = 0.05
    suggest_count: int = 3

    def __post_init__(self):
        _range('fuzzy', 'threshold', self.threshold, 0.7, 0.99)
        _range('fuzzy', 'margin', self.margin, 0.01, 0.3)
        _range('fuzzy', 'suggest_count', self.suggest_count, 1, 10)


#: Шифрование новых дисков (арх §13): выкл / вкл (шифр — умолчание либы).
VDISK_ENCRYPTION = ('off', 'on')
#: Предел FAT32 — 2 ТБ.
FAT32_MAX = 2 * 1024 ** 4


@dataclasses.dataclass
class VdiskStartupSettings:
    # Стартовый диск (арх §13 `[vdisks].startup`): имя, объём в байтах, кластер, видимость в списке дисков.
    name: str = ''
    size: int = 134217728
    cluster: int = 4096
    visible: bool = False

    def __post_init__(self):
        if not self.name.strip():
            raise ValueError('[vdisks].startup: name must not be empty')
        if not 1024 * 1024 <= self.size <= FAT32_MAX:
            raise ValueError(f'[vdisks].startup {self.name}: size must be 1 MiB – 2 TiB, got {self.size}')
        _range('vdisks', 'startup.cluster', self.cluster, 512, 65536)


@dataclasses.dataclass
class VdisksSettings:
    # Виртуальные диски (арх §13): умолчания новых дисков, квоты (агент / процесс / хост), стартовые диски.
    cluster: int = 4096
    encryption: str = 'on'
    max_disks_per_agent: int = 2
    max_disks_per_process: int = 128
    max_disks_per_host: int = 256
    max_disk_size: int = FAT32_MAX
    max_total_per_agent: int = 1024 ** 3
    max_total_per_process: int = 2 * 1024 ** 3
    max_total_per_host: int = 8 * 1024 ** 3
    dump_decrypt: bool = False
    dump_on_delete: bool = False
    dump_max_size: int = 256 * 1024 ** 2
    dump_per_agent_per_hour: int = 10
    watch_generation_ms: int = 1000
    startup: list[VdiskStartupSettings] = dataclasses.field(default_factory=list)

    def __post_init__(self):
        _range('vdisks', 'cluster', self.cluster, 512, 65536)
        if self.encryption not in VDISK_ENCRYPTION:
            raise ValueError(f'[vdisks].encryption must be one of {VDISK_ENCRYPTION}, got {self.encryption!r}')
        _range('vdisks', 'max_disks_per_agent', self.max_disks_per_agent, 0, 1024)
        _range('vdisks', 'max_disks_per_process', self.max_disks_per_process, 1, 4096)
        _range('vdisks', 'max_disks_per_host', self.max_disks_per_host, 1, 8192)
        _range('vdisks', 'max_disk_size', self.max_disk_size, 1024 * 1024, FAT32_MAX)
        for field in ('max_total_per_agent', 'max_total_per_process', 'max_total_per_host'):
            if getattr(self, field) < 1024 * 1024:
                raise ValueError(f'[vdisks].{field} must be at least 1 MiB, got {getattr(self, field)}')
        _range('vdisks', 'dump_max_size', self.dump_max_size, 1024 * 1024, FAT32_MAX)
        _range('vdisks', 'dump_per_agent_per_hour', self.dump_per_agent_per_hour, 0, 10000)
        _range('vdisks', 'watch_generation_ms', self.watch_generation_ms, 100, 600000)
        names = [disk.name.casefold() for disk in self.startup]
        if len(set(names)) != len(names):
            raise ValueError(f'[vdisks].startup: duplicate names {names}')


@dataclasses.dataclass
class SnapshotTreeSettings:
    # Дерево файлов в кадрах снимков (письмо gui 27.10): бюджет кадра, потолок модели, журнал, забвение контекстов.
    budget_bytes: int = 4 * 1024 * 1024
    max_entries: int = 500000
    journal_limit: int = 100000
    context_idle_sec: int = 600

    def __post_init__(self):
        _range('snapshot_tree', 'budget_bytes', self.budget_bytes, 64 * 1024, 1024 ** 3)
        _range('snapshot_tree', 'max_entries', self.max_entries, 1000, 10 ** 8)
        _range('snapshot_tree', 'journal_limit', self.journal_limit, 1000, 10 ** 8)
        _range('snapshot_tree', 'context_idle_sec', self.context_idle_sec, 10, 7 * 24 * 3600)


@dataclasses.dataclass
class FilesSettings:
    working_dir: WorkingDirSettings = dataclasses.field(default_factory=WorkingDirSettings)
    feed_projection: FeedProjectionSettings = dataclasses.field(default_factory=FeedProjectionSettings)
    safety: SafetySettings = dataclasses.field(default_factory=SafetySettings)
    write: WriteSettings = dataclasses.field(default_factory=WriteSettings)
    real_fs: RealFsSettings = dataclasses.field(default_factory=RealFsSettings)
    canonize: CanonizeSettings = dataclasses.field(default_factory=CanonizeSettings)
    feed_io: FeedIoSettings = dataclasses.field(default_factory=FeedIoSettings)
    tools: ToolsSettings = dataclasses.field(default_factory=ToolsSettings)
    encoding: EncodingSettings = dataclasses.field(default_factory=EncodingSettings)
    binary: BinarySettings = dataclasses.field(default_factory=BinarySettings)
    fuzzy: FuzzySettings = dataclasses.field(default_factory=FuzzySettings)
    vdisks: VdisksSettings = dataclasses.field(default_factory=VdisksSettings)
    snapshot_tree: SnapshotTreeSettings = dataclasses.field(default_factory=SnapshotTreeSettings)
