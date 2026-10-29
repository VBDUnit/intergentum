# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конфигурация запуска процесса системы — `LaunchConfiguration` (070 §2 п.2; ТЗ 1.14 §1 п.9).

Неизменяемый разбор аргументов командной строки: папка модулей, пути конфигов, протокол собственных stdin/stdout
(`--stdio_protocol=text|native`), источник корневой комнаты (`--root_room=settings|channel`), имя сегмента
глобальных переменных родителя, язык системы родителя, стартовое сообщение — хвост argv. Разбирает её точка входа
до ядра; ядру она отдаётся объектом (`Kernel(launch=…)`) — по ней тело процессной комнаты собирает тощий argv
ребёнка. Параметров корневой активности в argv нет никогда: они бывают жирными, argv виден всем в списке процессов,
а бинарное в него не влезает (030 §4.2) — они едут объектом `launch_params`.

Модуль — лист: argparse и dataclasses, никакого ввода-вывода.
"""
import argparse
import dataclasses
import os


#: Корень системы — каталог с пакетами `kernel/` и `launch/`; одно вычисление на всё ядро (ТЗ 1.15ж, пакет 4.10: X-15,
#: CH-09 — прежде комнаты брали его у воркера функциональным импортом). Строковая функция путей, не обращение к диску.
SYSTEM_ROOT = os.path.dirname(os.path.dirname(__file__))


def system_root():
    """Корень системы (каталог пакетов `kernel/` и `launch/`) — им живут процесс-ребёнок, воркер и сверка ядра."""
    return SYSTEM_ROOT

#: Протоколы собственных stdin/stdout (075 §6); по умолчанию — текстовый (человек, чужие программы).
STDIO_PROTOCOLS = ('text', 'native')
#: Источник параметров корневой комнаты: настройки модуля старта или объект `launch_params` по каналу.
ROOT_ROOM_SETTINGS = 'settings'
ROOT_ROOM_CHANNEL = 'channel'
ROOT_ROOMS = (ROOT_ROOM_SETTINGS, ROOT_ROOM_CHANNEL)
#: Потолок размера файла конфигурации, который точка входа читает мимо актов (защиты актов ещё нет): 16 МиБ —
#: табель модулей с хешами десятков тысяч файлов занимает единицы мегабайт; больше — не конфиг, а ошибка или атака.
LAUNCH_CONFIG_MAX_BYTES = 16 * 1024 * 1024


class LaunchConfigurationError(ValueError):
    """Аргументы запуска не по форме."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise LaunchConfigurationError(f'аргументы запуска: {message}')


@dataclasses.dataclass(frozen=True, slots=True)
class LaunchConfiguration:
    #: Папка модулей. Без `--modules` точка входа берёт папку `modules` системы (решение владельца 29.10); `None` в
    #: собранной конфигурации — «модулей нет» (ядро в одиночестве, тесты).
    modules_dir: str | None = None
    #: `--no_modules` — ядро без модулей явно: точка входа не подставляет папку по умолчанию.
    no_modules: bool = False
    #: Папка настроек пользователя (ТЗ `TZ_kernel_settings_storage_and_timers` §1): текущие настройки ядра и модулей,
    #: защищённые настройки, главный ключ. Не задана аргументом — точка входа кладёт сюда папку по ОС
    #: (`kernel.lib.settings_dir`); `None` — ядро без папки (встроенное, тесты): действуют умолчания, двери записи
    #: настроек отказывают.
    settings_dir: str | None = None
    modules_table_path: str | None = None
    kernel_table_path: str | None = None
    #: Политики ошибок (`error_processing.toml`, 080 §4; заход 1.16) — читает точка входа, как настройки ядра.
    error_processing_path: str | None = None
    stdio_protocol: str = 'text'
    root_room: str = ROOT_ROOM_SETTINGS
    globals_segment: str | None = None
    kernel_language: str | None = None
    bootlog_path: str | None = None
    start_message: str = ''

    @classmethod
    def parse(cls, argv):
        parser = _Parser(prog='launch.main', add_help=False, allow_abbrev=False)
        parser.add_argument('--modules', dest='modules_dir')
        parser.add_argument('--no_modules', action='store_true')
        parser.add_argument('--settings_dir', dest='settings_dir')
        parser.add_argument('--modules_table', dest='modules_table_path')
        parser.add_argument('--kernel_table', dest='kernel_table_path')
        parser.add_argument('--error_processing', dest='error_processing_path')
        parser.add_argument('--stdio_protocol', choices=STDIO_PROTOCOLS, default='text')
        parser.add_argument('--root_room', choices=ROOT_ROOMS, default=ROOT_ROOM_SETTINGS)
        parser.add_argument('--globals_segment')
        parser.add_argument('--kernel_language', choices=('ru', 'en', 'auto'))
        parser.add_argument('--bootlog')
        parser.add_argument('start', nargs='*')
        args = parser.parse_args(list(argv))
        if args.no_modules and args.modules_dir is not None:
            raise LaunchConfigurationError('аргументы запуска: --modules и --no_modules вместе не задаются')
        return cls(modules_dir=args.modules_dir, no_modules=args.no_modules, settings_dir=args.settings_dir,
                   modules_table_path=args.modules_table_path, kernel_table_path=args.kernel_table_path,
                   error_processing_path=args.error_processing_path, stdio_protocol=args.stdio_protocol,
                   root_room=args.root_room, globals_segment=args.globals_segment,
                   kernel_language=args.kernel_language, bootlog_path=args.bootlog,
                   start_message=' '.join(args.start))

    def child_arguments(self, *, globals_segment, kernel_language):
        """Тощий argv дочернего процесса-комнаты (030 §4.2 шаг 2): нативный протокол, корень по каналу, сегмент и
        язык родителя, те же пути модулей и конфигов. Стартового сообщения нет — оно едет объектом. Без папки модулей
        у родителя — `--no_modules` явно: иначе точка входа ребёнка подставила бы папку по умолчанию."""
        out = ['--stdio_protocol=native', f'--root_room={ROOT_ROOM_CHANNEL}']
        if self.modules_dir is not None:
            out.append(f'--modules={self.modules_dir}')
        else:
            out.append('--no_modules')
        if self.settings_dir is not None:
            out.append(f'--settings_dir={self.settings_dir}')
        if self.modules_table_path is not None:
            out.append(f'--modules_table={self.modules_table_path}')
        if self.kernel_table_path is not None:
            out.append(f'--kernel_table={self.kernel_table_path}')
        if self.error_processing_path is not None:
            out.append(f'--error_processing={self.error_processing_path}')
        if globals_segment is not None:
            out.append(f'--globals_segment={globals_segment}')
        if kernel_language is not None:
            out.append(f'--kernel_language={kernel_language}')
        return out
