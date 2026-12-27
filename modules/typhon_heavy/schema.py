# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля TyphonHeavy (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Сроков библиотеки здесь нет — ни предела задачи, ни предела ответа канала ядра ФС: модуль даёт ей метку «без
предела» (`host.NO_LIMIT`); сроки — механика ядра (таймаут тула), модуль лишь объявляет число (`tool_timeout_sec`).
Ожидания без предела идут в контексте тела тула — так обработчик канала зовёт файловые акты от его имени."""
import dataclasses


@dataclasses.dataclass
class PoolSettings:
    # Потолок процессов-песочниц модуля (арх §13: 1–256).
    max_workers: int = 8


@dataclasses.dataclass
class LimitsSettings:
    # Запас серотонина на запуск — «точка абсурда, а не бюджет» (арх §13); едет в заголовке кадра между процессами,
    # поэтому не больше 2³²−1 (библиотека проверяет до запуска). Умолчание — впятеро выше дефолта библиотеки (решение
    # владельца 12.11: решатели агента из трассы warbler требовали 297–606 млн при дефолте 200 млн; при ×5 бесконечный
    # цикл обрывается за ~3 минуты, раньше сторожа задачи библиотеки в 15 минут).
    # CANON-QUESTION: таблица арх typhon_heavy §13 называет умолчание 200 000 000 — «дефолт библиотеки».
    serotonin: int = 1_000_000_000
    # Множитель обоих гормонов для тяжёлых задач — в настройках, не в аргументе: аргумент показал бы агенту защиту.
    multiplier: int = 1
    # Потолок кортизола (памяти скрипта), байт — стартовое экспериментальное значение (вердикт архитектора).
    cortisol_cap_bytes: int = 1_073_741_824
    # Мягкий монитор пика памяти воркера и надбавка жёсткой стены ОС, МБ (0 — выключено).
    memory_cap_mb: int = 2048
    memory_hard_headroom_mb: int = 1024
    # Потолок вложений на запуск (арх §13; рекомендованное ограничение роли — то же число).
    max_attachments: int = 16
    # Число символов нового текста за запуск отдельно для локальных сообщений и публикаций.
    max_console_chars: int = 20000
    # Потолок последней отметки stdout при отмене или таймауте, внутри max_console_chars.
    max_stop_console_chars: int = 1024
    # Таймаут по умолчанию для менеджера тулов. Оператор переопределяет его в `[tool_timeouts]`.
    tool_timeout_sec: int = 600


@dataclasses.dataclass
class MountsSettings:
    # Окно чтения крупного файла через канал и порог «целиком одним обменом», байт (арх II.6.7: обмен стоит
    # серотонина, тянуть крупно; мегабайт — порядок буфера, при котором многогигабайтный файл не убивает воркер).
    read_window_bytes: int = 1_048_576
    inline_threshold_bytes: int = 1_048_576


@dataclasses.dataclass
class FacadesSettings:
    # Доп-каталоги пакетов помимо `.facades` загруженных модулей (арх §13). Рабочую папку сюда класть нельзя.
    extra_dirs: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class ScriptsSettings:
    auto_working_dir: bool = True
    auto_system_fonts: bool = True
    # Файлы из самого скрипта: `open`, `with`, `os`, `os.path` — под теми же правилами путей, что у методов пакетов
    # (флаг `script_files` библиотеки 0.9.0; решение владельца 10.11 — доступ к файлам из коробки).
    files: bool = True


#: Режимы ссылок библиотеки (TyphonHeavy 0.11.1, `link_mode`; решение владельца 12.11).
LINK_MODES = ('deny', 'deny_except', 'allow')
#: Запись списка исключений «папка системных шрифтов этой ОС» — её путь знает дверь шрифтов (`fonts.build`).
SYSTEM_FONTS = 'system_fonts'


@dataclasses.dataclass
class LinksSettings:
    # Режим ссылок в путях скрипта (решение владельца 12.11): запрещены везде / везде, кроме папок-исключений (там —
    # только чтение) / разрешены.
    mode: str = 'deny_except'
    # Папки-исключения: абсолютные пути либо `system_fonts`; абсолютность и отсутствие шаблонов проверяет библиотека.
    exceptions: list[str] = dataclasses.field(default_factory=lambda: [SYSTEM_FONTS])

    def __post_init__(self):
        if self.mode not in LINK_MODES:
            raise ValueError(f'[links].mode must be one of {", ".join(LINK_MODES)}, got {self.mode!r}')
        if not all(self.exceptions):
            raise ValueError(f'[links].exceptions: an empty path in {self.exceptions!r}')


@dataclasses.dataclass
class PromptSettings:
    # Порог, выше которого описание тула несёт только имена пакетов (арх §7, §13).
    inline_limit_tokens: int = 2000


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init` (генератор вариантов из-под замка не зовётся).
    variants: int = 8


@dataclasses.dataclass
class TyphonHeavySettings:
    pool: PoolSettings = dataclasses.field(default_factory=PoolSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    mounts: MountsSettings = dataclasses.field(default_factory=MountsSettings)
    facades: FacadesSettings = dataclasses.field(default_factory=FacadesSettings)
    scripts: ScriptsSettings = dataclasses.field(default_factory=ScriptsSettings)
    links: LinksSettings = dataclasses.field(default_factory=LinksSettings)
    prompt: PromptSettings = dataclasses.field(default_factory=PromptSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
