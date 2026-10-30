# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точка входа процесса системы: `python -m launch.main` (070 §2; ТЗ 1.14 §1 п.9) — до-ядерный код: циклом событий
владеет эта точка входа, ядро — библиотека.

Шаги 070 §2:
1. канал процесса — первым действием: бинарный режим (Windows), `os.dup(1)` сохраняет пайп к родителю под протокол,
   `os.dup2(2, 1)` отправляет любой посторонний вывод в stderr — канал стерилен по построению; консоль Windows (если
   stdin или stdout — она) — в UTF-8 до выхода процесса (`launch/console.py`, канон v26.127);
2. аргументы → неизменяемая `LaunchConfiguration`;
3. конфиги (`global_settings.toml`, табель модулей) — мимо актов (актов ещё нет) и только маленьким читателем
   (`launch/small_file_reader.py`): размер сверяется ДО чтения, путь и байты — в запись сборки, строка — в stderr;
   ошибка здесь — смерть с текстом в stderr (логгера и политики ошибок ещё нет);
4. путь boot-лога — ядру;
5. `Kernel` с каналом вверх — байты внешней среды над stdin и сохранённым stdout (`launch/environment.py`; ядро зовёт
   их только приватными актами `environment.*`), конфигурацией запуска и прочитанным мимо актов;
6. загрузка модулей — один раз;
7. цикл событий: первой строкой корутины — сигнал «цикл запущен»; дальше — ожидание завершения ядра (его просят модули,
   обычно bootstrap) и код выхода процесса — код завершения ядра.
Политики ошибок (`error_processing.toml`, 080 §4) — по аргументу `--error_processing`, тем же маленьким читателем;
не по форме — смерть с текстом. Слой 3 перехвата (080 §2 п.3) — здесь, не в ядре (070 §8): `sys.excepthook` и
обработчик исключений цикла ведут в воронку ядра, пока оно живо, и в голый stderr — когда уже нет (заход 1.16,
вердикт 6 открытия — разрешение архитектора на правку до-ядерного кода).
"""
import os
import sys

#: Код выхода «запуск не состоялся» (аргументы, конфиги, загрузка модулей): ядро не собрано или собрано не до конца.
EXIT_LAUNCH_FAILED = 2
#: Имя табеля модулей рядом с папкой модулей (арх 070 §7); пересчёт перечней — `tools/modules_table.py`.
MODULES_TABLE_NAME = 'modules_table.toml'
#: Папка модулей по умолчанию — в корне системы (решение владельца 29.10).
MODULES_FOLDER_NAME = 'modules'
#: Сигналы, на которые точка входа просит ядро завершиться: код выхода — 128 + номер сигнала (соглашение POSIX).
STOP_SIGNALS = ('SIGINT', 'SIGTERM')
#: Код выхода по Ctrl+C там, где сигнал приходит отменой главной задачи (Windows): 128 + SIGINT.
EXIT_INTERRUPTED = 128 + 2


class LaunchFileError(Exception):
    """Настройки ядра не по форме — текст для stderr."""


def _sterilize_stdout():
    """Шаг 1: сохранить пайп stdout под протокол, сам дескриптор 1 — в stderr. → сохранённый дескриптор."""
    if sys.platform == 'win32':
        import msvcrt
        msvcrt.setmode(0, os.O_BINARY)
        msvcrt.setmode(1, os.O_BINARY)
    saved = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return saved


def _modules_table_path(config):
    """Табель модулей: параметр `--modules_table`; без него — `modules_table.toml` рядом с папкой модулей (табель
    лежит там же, где модули, которые он описывает); нет ни того, ни другого — табеля нет (ни один модуль не
    критический и не хеширован). Явный путь едет ребёнку в argv (`child_arguments`); умолчание ребёнок выводит тем же
    правилом из того же `--modules`."""
    if config.modules_table_path is not None:
        return config.modules_table_path
    if config.modules_dir is None:
        return None
    candidate = os.path.join(os.path.dirname(os.path.abspath(config.modules_dir)), MODULES_TABLE_NAME)
    return candidate if os.path.isfile(candidate) else None


def _with_default_modules_dir(config):
    """Папка модулей по умолчанию (решение владельца 29.10): без `--modules` и без `--no_modules` — папка `modules`
    системы рядом с пакетами `kernel/` и `launch/`, от текущей папки процесса не зависит; `python -m launch.main`
    поднимает систему целиком. Папки нет — ядро в одиночестве, как с `--no_modules`."""
    if config.modules_dir is not None or config.no_modules:
        return config
    from kernel.launch_config import system_root
    folder = os.path.join(system_root(), MODULES_FOLDER_NAME)
    if not os.path.isdir(folder):
        return config
    import dataclasses
    return dataclasses.replace(config, modules_dir=folder)


def _with_absolute_modules_dir(config):
    """Папка модулей — абсолютным путём, пока известна текущая папка процесса: ядро раздаёт модулям пути их папок, и
    относительный `--modules modules` доходил до модулей относительным (каталог фасадов `typhon_heavy` его отвергает).
    Абсолютный путь едет и детям в argv."""
    if config.modules_dir is None or os.path.isabs(config.modules_dir):
        return config
    import dataclasses
    return dataclasses.replace(config, modules_dir=os.path.abspath(config.modules_dir))


def _with_settings_dir(config):
    """Папка настроек пользователя: `--settings_dir` либо папка по ОС (`kernel.lib.settings_dir`; ТЗ
    `TZ_kernel_settings_storage_and_timers` §1) — в конфигурацию запуска, чтобы ядро и дети знали одну и ту же."""
    if config.settings_dir is not None:
        return config
    import dataclasses
    from kernel.lib.settings_dir import settings_dir_for
    home = os.path.expanduser('~')
    return dataclasses.replace(config, settings_dir=settings_dir_for(sys.platform, os.environ,
                                                                     None if home == '~' else home, os.getcwd()))


def _settings(config, reader):
    """Настройки ядра: умолчания поставки (`kernel/settings.toml`), поверх — текущий файл из папки настроек
    (`<папка>/kernel/settings.toml`; битый — прошлая версия `.1`, нет и её — только умолчания)."""
    import tomllib
    from kernel.modules.errors import ModuleSettingsError
    from kernel.modules.settings_model import build_settings
    from kernel.settings import KERNEL_DEFAULTS_PATH, KernelSettings
    defaults_text = reader.read_bytes(KERNEL_DEFAULTS_PATH, 'умолчания настроек ядра').decode('utf-8')
    current_path = os.path.join(config.settings_dir, 'kernel', 'settings.toml')
    current = _current_kernel_settings(reader, current_path)
    storage = current.get('settings_storage', tomllib.loads(defaults_text).get('settings_storage'))
    # Слияние — тем же построителем, что у двери чтения настроек: ключи «про запас» (только разметка, без значения —
    # каталог свопа, путь главного ключа) из текущего файла действуют, наборы сущностей — целиком.
    try:
        merged = build_settings(target=None, defaults_text=defaults_text, current_values=current, storage=storage,
                                defaults_path=KERNEL_DEFAULTS_PATH, current_path=current_path, stamp=None,
                                changed_since_start=False)[1]
    except ModuleSettingsError as error:
        raise LaunchFileError(str(error)) from None
    for paths, what in ((merged.obsolete, 'имён уже нет в умолчаниях — не применяются'),
                        (merged.mismatched, 'значение не подходит типу умолчания — действует умолчание')):
        if paths:
            sys.stderr.write(f'launch: текущие настройки ядра «{current_path}»: '
                             f'{", ".join(".".join(path) for path in paths)} — {what}\n')
    values = merged.values
    # Ребёнок-комната: сегмент глобальных и язык — родителя (030 §4.2 шаг 2), поверх своих настроек.
    if config.globals_segment is not None:
        values['globals_segment'] = config.globals_segment
    if config.kernel_language is not None:
        values['kernel_language'] = config.kernel_language
    try:
        return KernelSettings(**values)
    except (TypeError, ValueError) as error:
        raise LaunchFileError(f'настройки ядра не по форме: {error}') from None


def _current_kernel_settings(reader, path):
    """Текущий файл ядра (нет — пусто); битый — прошлая версия со строкой в stderr, нет и её — пусто."""
    from launch.small_file_reader import SmallFileReaderError
    for candidate in (path, path + '.1'):
        if not os.path.isfile(candidate):
            continue
        try:
            return reader.read_toml(candidate, 'текущие настройки ядра')
        except SmallFileReaderError as error:
            sys.stderr.write(f'launch: {error} — берётся прошлая версия либо умолчания\n')
    return {}


def _error_policies(config, reader):
    from kernel.errors import ErrorPolicies, ErrorPoliciesError
    if not config.error_processing_path:
        return None
    raw = reader.read_toml(config.error_processing_path, os.path.basename(config.error_processing_path))
    try:
        return ErrorPolicies.from_raw(raw)
    except ErrorPoliciesError as error:
        raise LaunchFileError(f'политики ошибок не по форме: {error}') from None


def install_error_hooks(kernel, loop):
    """Слой 3 (080 §2 п.3): ловушки процесса — в воронку ядра, пока оно живо; иначе — штатный вывод в stderr."""
    def excepthook(error_type, error, trace):
        if kernel.is_alive():
            kernel.errors.kernel_handle_uncaught_exception_non_atomic(error_type, error, trace)
        else:
            sys.__excepthook__(error_type, error, trace)

    def loop_handler(failed_loop, context):
        if kernel.is_alive():
            kernel.errors.kernel_handle_loop_exception_non_atomic(failed_loop, context)
        else:
            failed_loop.default_exception_handler(context)
    sys.excepthook = excepthook
    loop.set_exception_handler(loop_handler)


def _die(text):
    sys.stderr.write(f'launch.main: {text}\n')
    sys.stderr.flush()
    return EXIT_LAUNCH_FAILED


async def _run(kernel):
    """Шаг 7: сигнал «цикл запущен», сигналы ОС → просьба завершиться, ожидание завершения ядра → код выхода."""
    kernel.kernel_attach_event_loop_non_atomic()
    import asyncio
    install_error_hooks(kernel, asyncio.get_running_loop())
    _attach_stop_signals(kernel)
    return await _wait_for_shutdown(kernel)


async def _wait_for_shutdown(kernel):
    """Ожидание завершения ядра → код выхода. Отмена этой задачи — Ctrl+C там, где у цикла нет обработчиков сигналов
    (Windows: `asyncio.run` отменяет главную задачу): просьба завершиться штатно с кодом 128 + SIGINT, как у
    обработчика сигналов на POSIX. Без этого отмена уходила наружу, после закрытия цикла вылетал KeyboardInterrupt, и
    перехватчик ядра ставил задачу завершения в закрытый цикл (находка владельца 29.10)."""
    import asyncio
    from sync.errors import WaitExhaustedError
    completed = kernel.shutdown_completed
    while not completed.try_wait():
        try:
            await completed.wait(lambda: not completed.try_wait())
        except WaitExhaustedError:
            continue                    # ожидание не вечное по построению: квант исчерпан — проверить и ждать дальше
        except asyncio.CancelledError:
            asyncio.current_task().uncancel()          # отмена принята: задача живёт дальше и ведёт завершение
            await kernel.kernel_shutdown_async(EXIT_INTERRUPTED)
    return kernel.exit_code if kernel.exit_code is not None else 0


async def _unload_after_failed_load(kernel):
    """Загрузка модулей отказала: цикл на время завершения — выгрузить загруженных и погасить ядро."""
    kernel.kernel_attach_event_loop_non_atomic()
    await kernel.kernel_shutdown_async(EXIT_LAUNCH_FAILED)


def _attach_stop_signals(kernel):
    import asyncio
    import signal
    from sync.tasks import spawn_task
    loop = asyncio.get_running_loop()
    for name in STOP_SIGNALS:
        number = getattr(signal, name, None)
        if number is None:
            continue

        def stop(number=number):
            spawn_task(lambda: kernel.kernel_shutdown_async(128 + number), name='launch.stop_signal')
        try:
            loop.add_signal_handler(number, stop)
        except (NotImplementedError, RuntimeError):
            pass                        # Windows: сигналов цикла нет — останавливают ядро модули (bootstrap)


def main(argv=None):
    saved = _sterilize_stdout()
    # Тем же шагом 1 — консоль в UTF-8 и обратно при выходе (`launch/console.py`, канон v26.127).
    from launch.console import platform_console_api, switch_console_to_utf8
    restore_console = switch_console_to_utf8((0, saved), platform_console_api(), sys.stderr)
    try:
        return _launch(saved, argv)
    finally:
        restore_console()


def _launch(saved, argv):
    """Шаги 2–7 над стерильным каналом `saved`. → код выхода процесса."""
    from kernel.launch_config import LAUNCH_CONFIG_MAX_BYTES
    from launch.small_file_reader import SmallFileReader, SmallFileReaderError
    # Все чтения мимо актов — только им: он же ведёт запись сборки (070 §2 п.3).
    reader = SmallFileReader(max_bytes=LAUNCH_CONFIG_MAX_BYTES)
    from kernel.channels import UplinkSpec
    from kernel.launch_config import LaunchConfiguration, LaunchConfigurationError
    try:
        config = _with_default_modules_dir(_with_absolute_modules_dir(
            _with_settings_dir(LaunchConfiguration.parse(sys.argv[1:] if argv is None else argv))))
        settings = _settings(config, reader)
        policies = _error_policies(config, reader)
        table_path = _modules_table_path(config)
        table = reader.read_toml(table_path, 'табель модулей') if table_path else None
        kernel_table = (reader.read_toml(config.kernel_table_path, 'таблица хешей ядра')
                        if config.kernel_table_path else None)
    except (LaunchConfigurationError, LaunchFileError, SmallFileReaderError) as error:
        return _die(str(error))
    from kernel.kernel import Kernel
    from launch.environment import stdio_environment
    kernel = Kernel(settings, bootlog_path=config.bootlog_path, boot_reads=reader.reads(),
                    uplink=UplinkSpec(config.stdio_protocol, environment=stdio_environment(0, saved)), launch=config,
                    kernel_table=kernel_table, error_policies=policies)
    if config.modules_dir is not None:
        failed = _load_modules(kernel, config.modules_dir, table)
        if failed is not None:
            return failed
    import asyncio
    return asyncio.run(_run(kernel))


def _load_modules(kernel, directory, table):
    """Шаг 6 → `None` либо код выхода. Отказ загрузки — все проблемы одним списком; модули, успевшие загрузиться,
    выгружает штатное завершение ядра в обратном порядке (ТЗ 1.15ж, пакет 6.21; вердикт 5.3 а), а не голая финализация
    подсистем. Любое другое исключение — тоже штатное завершение (ресурсы ядра: разделяемая память, потоки), и
    исключение летит дальше: процесс падает с ним (находка 30.10)."""
    import asyncio
    from kernel.modules import ModuleLoadError
    try:
        kernel.modules.kernel_load_modules_non_atomic(directory, table)
    except ModuleLoadError as error:
        asyncio.run(_unload_after_failed_load(kernel))
        return _die(f'модули не загружены: {error}')
    except BaseException:
        asyncio.run(_unload_after_failed_load(kernel))
        raise
    return None


if __name__ == '__main__':
    sys.exit(main())
