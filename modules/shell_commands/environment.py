# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Определение среды: какая платформа и какие оболочки установлены (арх §3, II.2).

Акта «найти программу по PATH» (вроде `which`) в ядре нет (вопрос В1 в отчёте захода), поэтому модуль ищет сам:
читает `PATH` атомарным актом `sys.env.get`, перебирает каталоги и проверяет кандидатов файловым актом `fs.file.info`
— ни одного голого `os.environ`/`shutil.which`/`os.path.exists`. Зовётся из `init` и из `restore_state` (оба вне
замка; синхронные акты законны): снимок мог приехать с другой машины, и набор оболочек пересобирается заново.

Оболочка выбирается аргументом тула, а не выдачей права (арх II.2.1): роль переносится между машинами, тул — нет.
Поэтому модель узнаёт из описания, какие оболочки за тулом стоят; тут мы их находим."""
import dataclasses
import os

from kernel.acts import names as act_names

#: Виды оболочек и то, как из них собирается argv. Имя вида — то, что агент пишет в аргументе `shell`.
BASH, SH, POWERSHELL, PWSH, CMD, WSL = 'bash', 'sh', 'powershell', 'pwsh', 'cmd', 'wsl'

#: Расширения исполняемых на Windows, если `PATHEXT` не прочитался.
DEFAULT_PATHEXT = ('.COM', '.EXE', '.BAT', '.CMD')


@dataclasses.dataclass(frozen=True)
class Shell:
    """Найденная оболочка: вид (имя для агента), путь к исполняемому, признак «через WSL» (пути линуксовые)."""
    kind: str
    executable: str
    via_wsl: bool = False

    def argv_for_command(self, command):
        """argv для строки команды (арх §3 «Аргументы запуска»)."""
        if self.via_wsl:
            return [self.executable, 'bash', '-c', command]
        if self.kind in (BASH, SH):
            return [self.executable, '-c', command]
        if self.kind in (POWERSHELL, PWSH):
            return [self.executable, '-NoProfile', '-NonInteractive', '-Command', command]
        if self.kind == CMD:
            return [self.executable, '/d', '/s', '/c', command]
        return [self.executable, '-c', command]

    def argv_for_file(self, path):
        """argv для запуска файла-скрипта (режим защиты хешем, вердикт 20.10): аргументы скрипту не передаются."""
        if self.via_wsl:
            return [self.executable, 'bash', path]
        if self.kind in (BASH, SH):
            return [self.executable, path]
        if self.kind in (POWERSHELL, PWSH):
            return [self.executable, '-NoProfile', '-NonInteractive', '-File', path]
        if self.kind == CMD:
            return [self.executable, '/d', '/s', '/c', path]
        return [self.executable, path]


@dataclasses.dataclass(frozen=True)
class Environment:
    system: str
    shells: tuple
    default: str
    wsl_present: bool

    def shell(self, name):
        """Оболочка по имени из аргумента `shell` (регистр не важен) либо `None`."""
        want = (name or '').strip().casefold()
        for shell in self.shells:
            if shell.kind.casefold() == want:
                return shell
        return None

    def default_shell(self):
        return self.shell(self.default)

    def names(self):
        return tuple(shell.kind for shell in self.shells)


class _Finder:
    """Поиск исполняемых по `PATH` файловым актом — кэширует разобранный `PATH` на одно определение среды."""

    def __init__(self, ctx, system):
        self._info = ctx.kernel_get_act_atomic(act_names.FS_FILE_INFO_ACT_NAME)
        self._windows = system == 'Windows'
        path = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run('PATH').value
        self._dirs = [part for part in (path or '').split(os.pathsep) if part]
        if self._windows:
            raw = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run('PATHEXT').value
            exts = tuple(e for e in (raw or '').split(os.pathsep) if e) or DEFAULT_PATHEXT
            self._exts = ('',) + tuple(exts)       # уже с расширением в имени — тоже проверяем
        else:
            self._exts = ('',)

    def _exists(self, candidate):
        try:
            return not self._info.run(candidate).value.is_dir
        except OSError:
            return False                            # нет файла или нет доступа — не кандидат

    def find(self, name):
        """Полный путь к первому найденному исполняемому с таким именем или `None`."""
        for directory in self._dirs:
            for ext in self._exts:
                candidate = os.path.join(directory, name + ext)
                if self._exists(candidate):
                    return candidate
        return None


def _extra_shells(finder, extra):
    """Дополнительные оболочки из `[shells].extra` строками «имя=путь» (без «=» — имя из пути)."""
    found = []
    for raw in extra or ():
        line = raw.strip()
        if not line:
            continue
        name, _, path = line.partition('=')
        name, path = (name.strip(), path.strip()) if path else (os.path.splitext(os.path.basename(line))[0], line)
        resolved = path if (os.path.isabs(path) and finder._exists(path)) else finder.find(path)
        if name and resolved:
            found.append(Shell(name, resolved))
    return found


def discover(ctx, settings):
    """Пересобрать сведения о среде: платформа и перечень оболочек. Ни одной оболочки — `None` (арх §4: тул тогда не
    регистрируется, а это решает `init`)."""
    system = ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
    finder = _Finder(ctx, system)
    shells = []
    if system == 'Windows':
        for kind in (POWERSHELL, PWSH):
            found = finder.find(kind)
            if found:
                shells.append(Shell(kind, found))
        cmd = finder.find('cmd') or ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run('COMSPEC').value
        if cmd:
            shells.append(Shell(CMD, cmd))
        if settings.shells.allow_wsl:
            wsl = finder.find('wsl')
            if wsl:
                shells.append(Shell(BASH, wsl, via_wsl=True))
    else:
        for kind in (BASH, SH):
            found = finder.find(kind)
            if found:
                shells.append(Shell(kind, found))
    shells.extend(_extra_shells(finder, settings.shells.extra))
    # Схлопнуть повтор имён (extra могла задать уже найденную оболочку): первая по порядку поиска побеждает.
    unique, seen = [], set()
    for shell in shells:
        if shell.kind not in seen:
            seen.add(shell.kind)
            unique.append(shell)
    if not unique:
        return None
    names = {shell.kind for shell in unique}
    if system == 'Windows':
        default = settings.shells.windows_default if settings.shells.windows_default in names else unique[0].kind
    else:
        default = BASH if BASH in names else (SH if SH in names else unique[0].kind)
    return Environment(system=system, shells=tuple(unique), default=default,
                       wsl_present=any(shell.via_wsl for shell in unique))
