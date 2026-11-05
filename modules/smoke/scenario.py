# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарий смоук-прогона (арх §II.4; ТЗ `TZ_module_smoke` §2): разбор `scenario.toml` и проверки до запуска —
чистые функции над прочитанными байтами; чтение папки сценария — актами в `folder.py`.

Сценарий неверен — `ScenarioError` с причиной словами: тул отказывает агенту, копия системы не запускается."""
import dataclasses
import os
import tomllib

SCENARIO_FILE = 'scenario.toml'
SCRIPT_FILE = 'script.ty'
WORKDIR = 'workdir'
ROLES = 'roles'
ROOT_AGENT = 'agent'
ROOT_TOOL = 'tool'
ROOT_KINDS = (ROOT_AGENT, ROOT_TOOL)
DEFAULT_ROLE = 'concierge'
#: Определение точки входа агентов в тексте скрипта: копия зовёт `agent(value)` на каждый ход (провайдер `SCENARIO`).
AGENT_ENTRY = 'def agent('
#: Имя сценария идёт в имя папки прогона: только латиница, цифры, `_` и `-`.
NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-')
TOP_KEYS = frozenset(('name', 'title', 'timeout_sec', 'root', 'expect'))
ROOT_KEYS = frozenset(('kind', 'role', 'name', 'args'))
EXPECT_KEYS = frozenset(('files', 'last_answer_contains'))


class ScenarioError(ValueError):
    """Сценарий неверен: причина — словами (уходит агенту и в сводку)."""


@dataclasses.dataclass(frozen=True)
class FileArgument:
    """Аргумент корня-тула, значение которого — текст файла папки сценария (`{ file = "…" }`)."""
    path: str


@dataclasses.dataclass(frozen=True)
class Root:
    kind: str
    role: str = ''
    name: str = ''
    #: Пары «имя аргумента → строка или `FileArgument`», по порядку объявления.
    args: tuple = ()


@dataclasses.dataclass(frozen=True)
class Scenario:
    folder: str
    name: str
    title: str
    timeout_sec: int
    root: Root
    expect_files: tuple = ()
    expect_phrase: str | None = None

    @property
    def script_path(self):
        return os.path.join(self.folder, SCRIPT_FILE)

    @property
    def workdir_path(self):
        return os.path.join(self.folder, WORKDIR)

    @property
    def roles_path(self):
        return os.path.join(self.folder, ROLES)


def _unknown(where, table, allowed):
    extra = sorted(set(table) - allowed)
    if extra:
        raise ScenarioError(f'{SCENARIO_FILE}: unknown key(s) {", ".join(extra)} in {where}; allowed: '
                            f'{", ".join(sorted(allowed))}')


def _text(where, value, *, empty=False):
    if not isinstance(value, str) or (not empty and not value):
        raise ScenarioError(f'{SCENARIO_FILE}: {where} must be a non-empty string, got {value!r}')
    return value


def inside(folder, relative):
    """Путь файла внутри папки сценария (абсолютный) — или `ScenarioError`, если путь уводит наружу."""
    if not isinstance(relative, str) or not relative or os.path.isabs(relative):
        raise ScenarioError(f'{SCENARIO_FILE}: a file path must be relative to the scenario folder, got {relative!r}')
    path = os.path.normpath(os.path.join(folder, relative))
    if path != folder and not path.startswith(folder.rstrip(os.sep) + os.sep):
        raise ScenarioError(f'{SCENARIO_FILE}: the file {relative!r} is outside the scenario folder')
    return path


def _root(folder, table):
    if table is None:
        return Root(ROOT_AGENT, role=DEFAULT_ROLE)
    if not isinstance(table, dict):
        raise ScenarioError(f'{SCENARIO_FILE}: [root] must be a table')
    _unknown('[root]', table, ROOT_KEYS)
    kind = table.get('kind', ROOT_AGENT)
    if kind not in ROOT_KINDS:
        raise ScenarioError(f'{SCENARIO_FILE}: [root].kind must be one of {", ".join(ROOT_KINDS)}, got {kind!r}')
    if kind == ROOT_AGENT:
        if 'name' in table or 'args' in table:
            raise ScenarioError(f'{SCENARIO_FILE}: an agent root takes role only, not name or args')
        return Root(ROOT_AGENT, role=_text('[root].role', table.get('role', DEFAULT_ROLE)))
    if 'role' in table:
        raise ScenarioError(f'{SCENARIO_FILE}: a tool root takes name and args, not role')
    args = table.get('args', {})
    if not isinstance(args, dict):
        raise ScenarioError(f'{SCENARIO_FILE}: [root.args] must be a table')
    pairs = []
    for key, value in args.items():
        if isinstance(value, dict):
            _unknown(f'[root.args].{key}', value, frozenset(('file',)))
            pairs.append((key, FileArgument(inside(folder, value.get('file')))))
        else:
            pairs.append((key, _text(f'[root.args].{key}', value, empty=True)))
    return Root(ROOT_TOOL, name=_text('[root].name', table.get('name')), args=tuple(pairs))


def _expect(folder, table):
    if table is None:
        return (), None
    if not isinstance(table, dict):
        raise ScenarioError(f'{SCENARIO_FILE}: [expect] must be a table')
    _unknown('[expect]', table, EXPECT_KEYS)
    files = table.get('files', [])
    if not isinstance(files, list) or not all(isinstance(item, str) and item for item in files):
        raise ScenarioError(f'{SCENARIO_FILE}: [expect].files must be a list of paths inside workdir/')
    workdir = os.path.join(folder, WORKDIR)
    for item in files:
        inside(workdir, item)
    phrase = table.get('last_answer_contains')
    if phrase is not None:
        _text('[expect].last_answer_contains', phrase)
    return tuple(files), phrase


def parse(folder, data, default_timeout):
    """Байты `scenario.toml` папки `folder` (абсолютный путь) → `Scenario` либо `ScenarioError`."""
    try:
        table = tomllib.loads(data.decode('utf-8'))
    except UnicodeDecodeError:
        raise ScenarioError(f'{SCENARIO_FILE} is not UTF-8 text') from None
    except tomllib.TOMLDecodeError as error:
        raise ScenarioError(f'{SCENARIO_FILE} is not valid TOML: {error}') from None
    _unknown('the file', table, TOP_KEYS)
    name = _text('name', table.get('name'))
    if not set(name) <= NAME_CHARS:
        raise ScenarioError(f'{SCENARIO_FILE}: name may hold only Latin letters, digits, _ and -, got {name!r}')
    title = _text('title', table.get('title', name))
    timeout = table.get('timeout_sec', default_timeout)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
        raise ScenarioError(f'{SCENARIO_FILE}: timeout_sec must be a positive integer of seconds, got {timeout!r}')
    files, phrase = _expect(folder, table.get('expect'))
    return Scenario(folder, name, title, timeout, _root(folder, table.get('root')), files, phrase)


def check_script(text):
    """Текст `script.ty`: обе точки входа должны быть. `agent` — по тексту (копия зовёт его сама, у родителя он не
    исполняется); `human` проверит первый вызов `human("")` (он и даёт первую реплику)."""
    if AGENT_ENTRY not in text:
        raise ScenarioError(f'{SCRIPT_FILE} has no agent(request) function: the copy calls it on every turn of '
                            f'every agent')
