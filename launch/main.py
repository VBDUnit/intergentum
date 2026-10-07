# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точка входа процесса системы: `python -m launch.main` (070 §2; ТЗ 1.14 §1 п.9) — до-ядерный код: циклом событий
владеет эта точка входа, ядро — библиотека.

Шаги 070 §2:
1. канал процесса — первым действием: бинарный режим (Windows), `os.dup(1)` сохраняет пайп к родителю под протокол,
   `os.dup2(2, 1)` отправляет любой посторонний вывод в stderr — канал стерилен по построению;
2. аргументы → неизменяемая `LaunchConfiguration`;
3. конфиги (`global_settings.toml`, табель модулей) — `tomllib` мимо актов (актов ещё нет), размер сверяется ДО чтения
   и читается не больше потолка + 1 байт: файл больше потолка — не конфиг, а ошибка или атака; ошибка здесь — смерть
   с текстом в stderr (логгера и политики ошибок ещё нет);
4. путь boot-лога — ядру;
5. `Kernel` с каналом вверх (сохранённый stdout, stdin) и конфигурацией запуска;
6. загрузка модулей — один раз;
7. цикл событий: первой строкой корутины — сигнал «цикл запущен»; дальше — ожидание завершения ядра (его просят модули,
   обычно bootstrap) и код выхода процесса — код завершения ядра.
Файла политик ошибок (`error_processing.toml`) пока нет: политик в ядре ещё нет (ТЗ 1.14 §6).
"""
import os
import sys

#: Код выхода «запуск не состоялся» (аргументы, конфиги, загрузка модулей): ядро не собрано или собрано не до конца.
EXIT_LAUNCH_FAILED = 2
#: Сигналы, на которые точка входа просит ядро завершиться: код выхода — 128 + номер сигнала (соглашение POSIX).
STOP_SIGNALS = ('SIGINT', 'SIGTERM')


class LaunchFileError(Exception):
    """Файл конфигурации не прочитан или не по форме — текст для stderr."""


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


def _read_config(path, label):
    """Конфиг мимо актов (070 §2 п.3): размер — до чтения, читается не больше потолка + 1 байт; → словарь TOML."""
    import tomllib
    from kernel.launch_config import LAUNCH_CONFIG_MAX_BYTES
    try:
        size = os.stat(path).st_size
    except OSError as error:
        raise LaunchFileError(f'{label} «{path}»: не прочитать — {error.strerror or error}') from None
    if size > LAUNCH_CONFIG_MAX_BYTES:
        raise LaunchFileError(f'{label} «{path}»: {size} байт больше потолка {LAUNCH_CONFIG_MAX_BYTES} — это не '
                              f'файл конфигурации; запуск остановлен')
    try:
        with open(path, 'rb') as stream:
            data = stream.read(LAUNCH_CONFIG_MAX_BYTES + 1)
    except OSError as error:
        raise LaunchFileError(f'{label} «{path}»: не прочитать — {error.strerror or error}') from None
    if len(data) > LAUNCH_CONFIG_MAX_BYTES:
        raise LaunchFileError(f'{label} «{path}»: вырос больше потолка {LAUNCH_CONFIG_MAX_BYTES} байт во время '
                              f'чтения — запуск остановлен')
    try:
        return tomllib.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise LaunchFileError(f'{label} «{path}»: не TOML — {error}') from None


def _settings(config):
    from kernel.settings import KernelSettings
    values = _read_config(config.settings_path, os.path.basename(config.settings_path)) if config.settings_path else {}
    # Ребёнок-комната: сегмент глобальных и язык — родителя (030 §4.2 шаг 2), поверх своих настроек.
    if config.globals_segment is not None:
        values['globals_segment'] = config.globals_segment
    if config.kernel_language is not None:
        values['kernel_language'] = config.kernel_language
    try:
        return KernelSettings(**values)
    except (TypeError, ValueError) as error:
        raise LaunchFileError(f'настройки ядра не по форме: {error}') from None


def _die(text):
    sys.stderr.write(f'launch.main: {text}\n')
    sys.stderr.flush()
    return EXIT_LAUNCH_FAILED


async def _run(kernel):
    """Шаг 7: сигнал «цикл запущен», сигналы ОС → просьба завершиться, ожидание завершения ядра → код выхода."""
    kernel.kernel_attach_event_loop_non_atomic()
    _attach_stop_signals(kernel)
    from sync.errors import WaitExhaustedError
    completed = kernel.shutdown_completed
    while not completed.try_wait():
        try:
            await completed.wait(lambda: not completed.try_wait())
        except WaitExhaustedError:
            continue                    # ожидание не вечное по построению: квант исчерпан — проверить и ждать дальше
    return kernel.exit_code if kernel.exit_code is not None else 0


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
    from kernel.channels import UplinkSpec
    from kernel.launch_config import LaunchConfiguration, LaunchConfigurationError
    try:
        config = LaunchConfiguration.parse(sys.argv[1:] if argv is None else argv)
        settings = _settings(config)
        table = _read_config(config.modules_table_path, 'табель модулей') if config.modules_table_path else None
    except (LaunchConfigurationError, LaunchFileError) as error:
        return _die(str(error))
    from kernel.kernel import Kernel
    kernel = Kernel(settings, bootlog_path=config.bootlog_path,
                    uplink=UplinkSpec(config.stdio_protocol, read_fd=0, write_fd=saved), launch=config)
    if config.modules_dir is not None:
        from kernel.modules import ModuleLoadError
        try:
            kernel.modules.kernel_load_modules_non_atomic(config.modules_dir, table)
        except ModuleLoadError as error:
            kernel.shutdown()
            return _die(f'модули не загружены: {error}')
    import asyncio
    return asyncio.run(_run(kernel))


if __name__ == '__main__':
    sys.exit(main())
