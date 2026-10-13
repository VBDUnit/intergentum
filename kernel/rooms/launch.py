# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запуск системы самой собой — `kernel_spawn_self_process_async` (070 §5; 030 §4.2 шаг 2; записка §4.3, §8).

Тощий argv ребёнка: точка входа `launch.main`, нативный протокол, корень по каналу, сегмент глобальных и язык
родителя, пути модулей и конфигов из конфигурации запуска родителя. Параметров корневой в argv нет — они едут
объектом `launch_params`. Контейнер — то же самое внутри `docker run -i`: изнутри стенки цепочка неотличима от
процесса (030 §4.3); своя разделяемая память контейнера (без `--ipc=host`), корень системы примонтирован только на
чтение."""
import os

from kernel.launch_config import system_root
from kernel.transport import ChildProcess

#: Точка входа системы (070 §1: доядерный код живёт пакетом `launch/`).
ENTRY_MODULE = 'launch.main'
#: Где система лежит внутри контейнера: примонтированный только на чтение корень (стоковый образ без поставки своего).
CONTAINER_ROOT = '/fmaos'


def child_argv(kernel, *, in_container=False):
    """Аргументы точки входа ребёнка по конфигурации запуска родителя."""
    config = kernel.launch_configuration
    arguments = config.child_arguments(globals_segment=None if in_container else kernel.globals.segment_name,
                                       kernel_language=kernel.language)
    if in_container:
        root = system_root()
        arguments = [_into_container(argument, root) for argument in arguments]
    return arguments


def _into_container(argument, root):
    """Пути аргументов — в пространство контейнера: корень системы смонтирован в `CONTAINER_ROOT`."""
    if '=' not in argument:
        return argument
    key, value = argument.split('=', 1)
    if os.path.isabs(value) and (value == root or value.startswith(root + os.sep)):
        value = CONTAINER_ROOT + value[len(root):].replace(os.sep, '/')
    return f'{key}={value}'


def container_command(kernel, arguments, *, name):
    """`docker run -i --rm --name <имя> …` с образом и лимитами из настроек ядра (ТЗ 1.14 §1 п.15); имя — по id
    комнаты: по нему жнец останавливает контейнер у демона (ТЗ 1.15ж, пакет 6.12; арх 030 §4.3)."""
    settings = kernel.settings
    root = system_root()
    command = [settings.container_runtime, 'run', '-i', '--rm', '--init', '--name', name,
               '--memory', settings.container_memory, '--pids-limit', str(settings.container_pids_limit),
               '--shm-size', settings.container_shm_size,
               '-v', f'{root}:{CONTAINER_ROOT}:ro', '-w', CONTAINER_ROOT,
               '-e', 'PYTHONDONTWRITEBYTECODE=1']
    from kernel.snapshots.delivery import CONTAINER_BODIES_ROOT, container_bodies_dir
    bodies_dir = container_bodies_dir(kernel)
    if bodies_dir is not None:                   # тела снимков хоста — только на чтение (ТЗ 1.15 §1 п.36, `mount`)
        command += ['-v', f'{bodies_dir}:{CONTAINER_BODIES_ROOT}:ro']
    if settings.container_cpus:
        command += ['--cpus', str(settings.container_cpus)]
    command += [settings.container_image, 'python', '-m', ENTRY_MODULE, *arguments]
    return command


async def kernel_spawn_self_process_async(kernel, *, name, in_container=False, container_name=None):
    """Запустить систему саму собой: отдельным процессом (`-m launch.main` текущим интерпретатором) или в контейнере.
    Процесс — в своей группе: снос добивает его вместе с потомками. Вернуть `ChildProcess`."""
    arguments = child_argv(kernel, in_container=in_container)
    if in_container:
        argv = container_command(kernel, arguments, name=container_name)
    else:
        argv = (kernel.executable, '-m', ENTRY_MODULE, *arguments)
    return await ChildProcess.spawn_async(kernel, tuple(argv), cwd=system_root(), new_group=True, name=name)
