# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения о среде исполнения скриптов (арх §4 `init` п.2, II.3, II.5.1): интерпретатор, платформа, режим изоляции.

**Интерпретатор.** Модуль окружениями не управляет (арх II.5.1): есть одна настройка — путь `[runtime].interpreter`.
Пусто — ищем `python3`, затем `python` по `PATH` (акта «найти программу» в ядре нет: `PATH` читается атомарным актом
`sys.env.get`, кандидаты проверяются файловым актом `fs.file.info`); не нашли — интерпретатор самой системы (акт
`sys.executable`). Указанный путь, которого нет, — ERROR `interpreter_missing`, тул не регистрируется (арх §14а).

**Изоляция.** Всегда отдельный процесс (арх II.3.1). Контейнер — отдельный заход (профиль контейнера — TODO канона
§18, решение архитектора 21.10): режим `docker` откатывается на процесс с WARNING `docker_unavailable`, режим `auto`
— на процесс без оповещения (контейнера нет по построению, а не по сбою; агент видит режим в описании тула).

Собирается в `init` синхронными актами (`init` зовётся вне замка) и держится целиком до выгрузки."""
import dataclasses
import os

import kernel
from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING

WINDOWS = 'Windows'
#: Разделитель списков путей по ОС (`PATH`): свойство ОС — берётся по платформе из акта, а не `os.pathsep`.
PATH_SEPARATORS = {False: ':', True: ';'}
#: Имена интерпретатора для поиска по `PATH` — по порядку.
CANDIDATES = ('python3', 'python')
#: Расширения исполняемых на Windows, если `PATHEXT` не прочитался.
DEFAULT_PATHEXT = ('.EXE', '.BAT', '.CMD')
PROCESS, DOCKER, AUTO = 'process', 'docker', 'auto'
#: Корень пакетов системы — воркер берёт оттуда протокол рамок ядра и сразу убирает корень из пути импорта.
SYSTEM_ROOT = os.path.dirname(os.path.dirname(kernel.__file__))
WORKER_PATH = os.path.join(os.path.dirname(__file__), 'external_environment', 'worker.py')


@dataclasses.dataclass(frozen=True)
class Runtime:
    interpreter: str
    system: str             # Linux / Windows / Darwin — акт `sys.platform`
    release: str
    isolation: str          # где исполняется: сейчас всегда `process`
    origin: str             # откуда взят интерпретатор: setting / path / system

    def argv(self, unbuffered):
        """Командная строка воркера: без `-I` и `-s` — скрипту нужны библиотеки, установленные пользователем."""
        return [self.interpreter] + (['-u'] if unbuffered else []) + [WORKER_PATH, SYSTEM_ROOT]


def _act(ctx, name):
    return ctx.kernel_get_act_atomic(name)


def _is_file(ctx, path):
    try:
        return not _act(ctx, act_names.FS_FILE_INFO_ACT_NAME).run(path).value.is_dir
    except OSError:
        return False                            # нет файла или нет доступа — не кандидат


def _search_path(ctx, windows):
    separator = PATH_SEPARATORS[windows]
    raw = _act(ctx, act_names.ENV_GET_ACT_NAME).run('PATH').value or ''
    extensions = ('',)
    if windows:
        pathext = _act(ctx, act_names.ENV_GET_ACT_NAME).run('PATHEXT').value
        extensions = tuple(item for item in (pathext or '').split(separator) if item) or DEFAULT_PATHEXT
    for name in CANDIDATES:
        for directory in (part for part in raw.split(separator) if part):
            for extension in extensions:
                candidate = os.path.join(directory, name + extension)
                if _is_file(ctx, candidate):
                    return candidate
    return None


def _isolation(ctx, settings):
    mode = settings.isolation.mode
    if mode == DOCKER:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'python_scripts.docker_unavailable',
                                 {'mode': mode, 'reason': 'container isolation is not implemented yet'})
    return PROCESS


def discover(ctx, settings):
    """Сведения о среде или `None`, если указанного интерпретатора нет (тул тогда не регистрируется)."""
    platform = _act(ctx, act_names.PLATFORM_ACT_NAME).run().value
    windows = platform.system == WINDOWS
    configured = settings.runtime.interpreter.strip()
    if configured:
        if not _is_file(ctx, configured):
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'python_scripts.interpreter_missing', {'interpreter': configured})
            return None
        interpreter, origin = configured, 'setting'
    else:
        found = _search_path(ctx, windows)
        interpreter, origin = (found, 'path') if found else (_act(ctx, act_names.EXECUTABLE_ACT_NAME).run().value,
                                                             'system')
    return Runtime(interpreter=interpreter, system=platform.system, release=platform.release,
                   isolation=_isolation(ctx, settings), origin=origin)
