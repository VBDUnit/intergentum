# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля запуска Python (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Сроков исполнения здесь нет, кроме объявляемого менеджеру тулов (`tool_timeout_sec`): сроки — механика ядра (арх §8б)."""
import dataclasses


@dataclasses.dataclass
class PoolSettings:
    # Потолок одновременно живых процессов Python (арх §13: 1–64).
    max_workers: int = 4


@dataclasses.dataclass
class RuntimeSettings:
    # Путь к интерпретатору; пусто — искать в системе (арх §13, II.5.1: модуль окружениями не управляет).
    interpreter: str = ''
    # Без буферизации вывода — иначе печать приезжает пачкой в конце (арх II.8 «Про буферизацию»).
    unbuffered: bool = True
    # Снимать отпечаток окружения перед запуском (арх II.5.3).
    fingerprint: bool = True


@dataclasses.dataclass
class IsolationSettings:
    # process / docker / auto (арх §13, II.3). Контейнер — отдельный заход (профиль контейнера — TODO канона §18).
    mode: str = 'auto'
    image: str = ''
    network: str = 'none'


@dataclasses.dataclass
class LimitsSettings:
    # Потолок памяти воркера, МБ (арх §13: 64–32768); 0 — без стены.
    memory_cap_mb: int = 2048
    # Потолки sfs (арх §13, II.6.4): защита нашего процесса от объёма, не от скрипта; -1 — без предела. 512 МиБ — порядок
    # самого крупного честного вложения, которое скрипт пишет за прогон; тысяча записей — с запасом на пакетную обработку.
    sfs_max_bytes: int = 536_870_912
    sfs_max_writes: int = 1000
    # Размер одной записи (арх II.6.4 «размер одной операции»; в таблице §13 его нет — в отчёт); -1 — без предела.
    sfs_max_operation_bytes: int = -1
    # Потолок вложений на запуск (рекомендованное ограничение роли «не более N чанков», арх §7).
    max_attachments: int = 16
    # Потолок вывода в финальном сообщении, символов (арх §13: 0–1000000).
    max_console_chars: int = 20000
    # Таймаут тула, объявляемый менеджеру тулов (арх §8б, §13: 10–86400, по умолчанию 1800).
    tool_timeout_sec: int = 1800


@dataclasses.dataclass
class MountsSettings:
    # Имена точек монтирования (арх §13): лентовые папки живут в затенённых файловых актах модуля работы с файлами.
    uploads_name: str = '/mnt/feed'
    temp_name: str = '/mnt/temp'
    outputs_name: str = '/mnt/results'
    # Окно чтения крупного файла через канал и порог «целиком одним обменом», байт: мегабайт — порядок буфера, при
    # котором многогигабайтный файл не съедает память воркера, а мелкий едет одним обменом.
    read_window_bytes: int = 1_048_576
    inline_threshold_bytes: int = 1_048_576


@dataclasses.dataclass
class FacadesSettings:
    # Доп-каталоги пакетов помимо `.facades` загруженных модулей (арх §13); рабочую папку сюда класть нельзя.
    extra_dirs: list[str] = dataclasses.field(default_factory=list)


#: Режимы ссылок слоя правил (`milieu_fs` 0.11.1, `link_mode`; решение владельца 12.11).
LINK_MODES = ('deny', 'deny_except', 'allow')
#: Запись списка исключений «папка системных шрифтов этой ОС» — путь по ОС отдаёт `fontgate.root_for`.
SYSTEM_FONTS = 'system_fonts'


@dataclasses.dataclass
class LinksSettings:
    # Режим ссылок в путях скрипта (решение владельца 12.11): запрещены везде / везде, кроме папок-исключений (там —
    # только чтение) / разрешены.
    mode: str = 'deny_except'
    # Папки-исключения: абсолютные пути либо `system_fonts`; абсолютность и отсутствие шаблонов проверяет слой правил.
    exceptions: list[str] = dataclasses.field(default_factory=lambda: [SYSTEM_FONTS])

    def __post_init__(self):
        if self.mode not in LINK_MODES:
            raise ValueError(f'[links].mode must be one of {", ".join(LINK_MODES)}, got {self.mode!r}')
        if not all(self.exceptions):
            raise ValueError(f'[links].exceptions: an empty path in {self.exceptions!r}')


@dataclasses.dataclass
class HashSettings:
    # Защита файла-скрипта хешем (концепт «Защита запускаемого файла хэшем»): потоковый расчёт, файл до 1 ГиБ.
    algorithm: str = 'sha256'
    max_file_bytes: int = 1_073_741_824


@dataclasses.dataclass
class PromptSettings:
    # Порог, выше которого описание тула несёт только имена пакетов (как у TyphonHeavy, арх §7).
    inline_limit_tokens: int = 2000


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init` (генератор вариантов из-под замка не зовётся).
    variants: int = 8


@dataclasses.dataclass
class PythonScriptsSettings:
    pool: PoolSettings = dataclasses.field(default_factory=PoolSettings)
    runtime: RuntimeSettings = dataclasses.field(default_factory=RuntimeSettings)
    isolation: IsolationSettings = dataclasses.field(default_factory=IsolationSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    mounts: MountsSettings = dataclasses.field(default_factory=MountsSettings)
    facades: FacadesSettings = dataclasses.field(default_factory=FacadesSettings)
    links: LinksSettings = dataclasses.field(default_factory=LinksSettings)
    hash: HashSettings = dataclasses.field(default_factory=HashSettings)
    prompt: PromptSettings = dataclasses.field(default_factory=PromptSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
