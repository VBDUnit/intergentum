# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Папка прогона (арх §II.2; ТЗ `TZ_module_smoke` §4, §5) — актами `fs.*`: создание, копии сценария, настройки и
табель копии системы.

```
<рабочая папка>/<[run].runs_dir>/<имя сценария>_<ГГГГММДД-ЧЧММСС>/
  settings/            папка пользователя копии (--settings_dir)
  modules_table.toml   табель копии (--modules_table)
  bootlog.txt          журнал старта копии (--bootlog)
  swap/                своп блоков копии
  workdir/             рабочая папка копии; трасса — workdir/recordings/
  summary.md           сводка
```

Настройки копии — два слоя, как у любой системы: умолчания поставки лежат в модулях (у копии те же), подменяется
только папка пользователя. `stock` — в ней только файлы смоука; `user` — ещё файлы `settings.toml` пользователя всех
модулей, кроме тех, которыми управляет смоук (`templates.MANAGED_MODULES`), и кроме ядра (ответ В10: файл ядра —
всегда смоука). `settings.bin` (защищённые настройки) не копируется."""
import dataclasses
import os

from kernel.acts import names as act_names
from modules.diag_smoke import templates
from modules.diag_smoke.scenario import SCENARIO_FILE, SCRIPT_FILE, FileArgument, ScenarioError

SETTINGS = 'settings'
MODULES = 'modules'
KERNEL = 'kernel'
SETTINGS_FILE = 'settings.toml'
TABLE = 'modules_table.toml'
BOOTLOG = 'bootlog.txt'
SWAP = 'swap'
WORKDIR = 'workdir'
WORKDIR_ROLES = '.roles'
KEY_FILE = 'local.bin'
SUMMARY = 'summary.md'
#: Копия сценария в папке прогона (решение владельца 05.11): копия системы читает скрипт отсюда — прогон
#: воспроизводим по своей папке, правка сценария во время прогона его не трогает.
SCENARIO = 'scenario'
RECORDINGS = 'recordings'
_READ = act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)
_WRITE = act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME)
_LIST = act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME)
_MKDIR = act_names.async_twin(act_names.FS_DIR_CREATE_ACT_NAME)
_EXISTS = act_names.async_twin(act_names.FS_FILE_EXISTS_ACT_NAME)


@dataclasses.dataclass(frozen=True)
class RunFolder:
    path: str

    def at(self, *parts):
        return os.path.join(self.path, *parts)

    @property
    def settings(self):
        return self.at(SETTINGS)

    @property
    def table(self):
        return self.at(TABLE)

    @property
    def bootlog(self):
        return self.at(BOOTLOG)

    @property
    def workdir(self):
        return self.at(WORKDIR)

    @property
    def summary(self):
        return self.at(SUMMARY)

    @property
    def script(self):
        return self.at(SCENARIO, SCRIPT_FILE)


class Files:
    """Акты файлов от имени модуля."""

    def __init__(self, ctx):
        self._ctx = ctx

    async def _run(self, name, *args):
        return (await self._ctx.kernel_get_act_atomic(name).run_async(*args)).value

    async def read(self, path):
        return await self._run(_READ, path)

    async def write(self, path, data):
        await self._run(_WRITE, path, data)

    async def write_text(self, path, text):
        await self.write(path, text.encode('utf-8'))

    async def listing(self, path):
        return await self._run(_LIST, path)

    async def mkdir(self, path):
        await self._run(_MKDIR, path, True)

    async def exists(self, path):
        return await self._run(_EXISTS, path)


async def create(files, base, name, stamp):
    """Новая папка прогона `<base>/<name>_<stamp>` (занятое имя — суффикс `_2`, `_3`, …)."""
    await files.mkdir(base)
    candidate, number = os.path.join(base, f'{name}_{stamp}'), 1
    while await files.exists(candidate):
        number += 1
        candidate = os.path.join(base, f'{name}_{stamp}_{number}')
    await files.mkdir(candidate)
    folder = RunFolder(candidate)
    for path in (folder.settings, folder.at(SWAP), folder.workdir):
        await files.mkdir(path)
    return folder


async def copy_tree(files, source, target, budget):
    """Скопировать папку побайтово с подпапками; `budget` — `[байт, файлов]` на весь прогон (уменьшается)."""
    await files.mkdir(target)
    for entry in await files.listing(source):
        src, dst = os.path.join(source, entry.name), os.path.join(target, entry.name)
        if entry.is_dir:
            await copy_tree(files, src, dst, budget)
            continue
        if not entry.is_file:
            continue
        data = await files.read(src)
        budget[0] -= len(data)
        budget[1] -= 1
        if budget[0] < 0 or budget[1] < 0:
            raise ScenarioError('the scenario starter files are larger than the smoke module allows '
                                '([run].max_copy_bytes, [run].max_copy_files)')
        await files.write(dst, data)


async def copy_scenario(files, scenario, folder, budget, source):
    """`scenario.toml` и `script.ty` (`source` — текст, уже прочитанный и проверенный) → `scenario/` прогона;
    `workdir/` сценария → `workdir/` прогона; `roles/*.md` → `workdir/.roles/`."""
    await files.mkdir(folder.at(SCENARIO))
    await files.write(folder.at(SCENARIO, SCENARIO_FILE), await files.read(os.path.join(scenario.folder, SCENARIO_FILE)))
    await files.write_text(folder.script, source)
    if await files.exists(scenario.workdir_path):
        await copy_tree(files, scenario.workdir_path, folder.workdir, budget)
    if await files.exists(scenario.roles_path):
        await files.mkdir(os.path.join(folder.workdir, WORKDIR_ROLES))
        for entry in await files.listing(scenario.roles_path):
            if entry.is_file and entry.name.endswith('.md'):
                data = await files.read(os.path.join(scenario.roles_path, entry.name))
                await files.write(os.path.join(folder.workdir, WORKDIR_ROLES, entry.name), data)


async def copy_user_settings(files, user_dir, folder):
    """Режим `user`: файлы `settings.toml` пользователя по модулям — кроме модулей смоука; ядро — не копируется."""
    modules = os.path.join(user_dir, MODULES)
    if not await files.exists(modules):
        return ()
    copied = []
    for entry in await files.listing(modules):
        if not entry.is_dir or entry.name in templates.MANAGED_MODULES:
            continue
        source = os.path.join(modules, entry.name, SETTINGS_FILE)
        if not await files.exists(source):
            continue
        target = os.path.join(folder.settings, MODULES, entry.name)
        await files.mkdir(target)
        await files.write(os.path.join(target, SETTINGS_FILE), await files.read(source))
        copied.append(entry.name)
    return tuple(copied)


async def write_managed(files, scenario, folder, stock_providers):
    """Файлы смоука: шесть модулей и ядро."""
    texts = {}
    for _key, value in scenario.root.args:
        if isinstance(value, FileArgument):
            try:
                texts[value.path] = (await files.read(value.path)).decode('utf-8')
            except (FileNotFoundError, IsADirectoryError):
                raise ScenarioError(f'there is no file {value.path} for an argument of the root tool') from None
            except UnicodeDecodeError:
                raise ScenarioError(f'the file {value.path} for an argument of the root tool is not UTF-8') from None
    managed = {
        templates.INFERENCE: templates.inference(folder.script, stock_providers),
        templates.BOOTSTRAP: templates.bootstrap(scenario.root, texts),
        templates.FILES: templates.files(folder.workdir),
        templates.ROLES: templates.roles(),
        templates.RECORDER: templates.recorder(),
        templates.GUI: templates.disabled_module(),
        templates.SMOKE: templates.disabled_module(),
    }
    for module, text in managed.items():
        target = os.path.join(folder.settings, MODULES, module)
        await files.mkdir(target)
        await files.write_text(os.path.join(target, SETTINGS_FILE), text)
    await files.mkdir(os.path.join(folder.settings, KERNEL))
    await files.write_text(os.path.join(folder.settings, KERNEL, SETTINGS_FILE),
                           templates.kernel(folder.at(SWAP), folder.at(KEY_FILE)))


async def write_table(files, source, folder):
    """Табель копии — табель системы с некритическим `gui`."""
    try:
        text = (await files.read(source)).decode('utf-8')
    except FileNotFoundError:
        raise ScenarioError(f'there is no module table {source} of this system') from None
    await files.write_text(folder.table, templates.modules_table(text))


async def size_of(files, path):
    """Сколько байт занимает папка со всем содержимым (размер файлов; папки без размера — ноль)."""
    total = 0
    for entry in await files.listing(path):
        if entry.is_dir:
            total += await size_of(files, os.path.join(path, entry.name))
        elif entry.is_file and entry.size:
            total += entry.size
    return total


async def workdir_files(files, workdir, limit):
    """Файлы рабочей папки копии в конце (без трассы): пары «относительный путь, размер», не больше `limit`."""
    out = []

    async def walk(path, relative):
        for entry in sorted(await files.listing(path), key=lambda item: item.name):
            if len(out) >= limit:
                return
            child = os.path.join(relative, entry.name) if relative else entry.name
            if entry.is_dir:
                if not relative and entry.name == RECORDINGS:
                    continue
                await walk(os.path.join(path, entry.name), child)
            elif entry.is_file:
                out.append((child, entry.size))
    if await files.exists(workdir):
        await walk(workdir, '')
    return tuple(out)
