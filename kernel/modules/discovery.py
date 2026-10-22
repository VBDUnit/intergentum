# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обнаружение модулей (арх 060 «Обнаружение», «Имя модуля», «Коллизии»; ТЗ 1.13 §2.1): обход папки модулей актами,
чтение `settings.toml`, валидация `[module]` и `[tool_timeouts]`, каноническое имя с гейтами, небезопасные папки,
коллизии имён и их разрешение, гейт единственности бесконечного приоритета.

Внешний мир — только актами `fs.dir.list`, `fs.file.exists`, `fs.file.read` (синхронные; загрузка идёт до запуска
цикла). Кандидат с проблемой несёт её текст — решение о тяжести (критический → старт невозможен) принимает менеджер.
"""
import dataclasses
import math
import os
import tomllib

from kernel.acts import names as act_names
from kernel.lib.names import check_identifier, check_not_kernel_name
from kernel.lib.validation import ValidationError, validate
from kernel.modules.model import MAIN_FILE, SETTINGS_FILE, ModuleManifest

UNSAFE_PREFIX = 'unsafe_'
UNSAFE_SUFFIX = '_unsafe'


class _NameError(ValueError):
    pass


@dataclasses.dataclass(slots=True)
class Candidate:
    """Папка с `main.py`: манифест, сырые настройки, каноническое имя, признак небезопасности, проблема (если есть)."""

    folder_name: str
    path: str
    manifest: ModuleManifest | None = None
    settings: dict = dataclasses.field(default_factory=dict)
    tool_timeouts: dict = dataclasses.field(default_factory=dict)
    name: str | None = None
    unsafe: bool = False
    problem: str | None = None

    @property
    def priority(self):
        return self.manifest.priority if self.manifest is not None else 0.0


def is_unsafe_folder(folder_name):
    """Небезопасный модуль — по имени папки, без учёта регистра (ТЗ §1 п.10)."""
    key = folder_name.casefold()
    return key.startswith(UNSAFE_PREFIX) or key.endswith(UNSAFE_SUFFIX)


def canonical_name(text, what):
    """Каноническое имя модуля: латиница, цифры, `_`, первый символ — буква, не выдаёт себя за ядро."""
    key = check_identifier(text, _NameError, what)
    if not key[0].isalpha():
        raise _NameError(f'{what} «{text}»: первый символ — буква (арх 060 «Имя модуля»)')
    check_not_kernel_name(key, _NameError, what)
    return key


def _read_settings(acts, path):
    """`settings.toml` папки как словарь (нет файла — пустой); не читается — `ValueError` с текстом."""
    settings_path = os.path.join(path, SETTINGS_FILE)
    if not acts.kernel_get_act_atomic(act_names.FS_FILE_EXISTS_ACT_NAME).run(settings_path).value:
        return {}
    data = acts.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(settings_path).value
    try:
        return tomllib.loads(bytes(data).decode('utf-8-sig'))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f'{SETTINGS_FILE} не читается: {error}') from None


def tool_timeouts_of(raw):
    """Секция `[tool_timeouts]` разобранного `settings.toml`: «тул → секунды» (целые ≥ 0); иначе `ValueError`."""
    section = raw.get('tool_timeouts', {})
    if not isinstance(section, dict):
        raise ValueError('[tool_timeouts]: ожидается таблица «тул = секунды»')
    for key, value in section.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f'[tool_timeouts].{key}: секунды — целое ≥ 0, получено {value!r}')
    return dict(section)


def discover(acts, directory):
    """Кандидаты папки модулей; папка без `main.py` — не модуль (в `skipped`). Вернуть `(кандидаты, пропущенные)`."""
    if not isinstance(directory, str) or not directory:
        raise ValueError('папка модулей — непустая строка пути')
    listing = acts.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME).run(directory).value
    exists = acts.kernel_get_act_atomic(act_names.FS_FILE_EXISTS_ACT_NAME)
    candidates, skipped = [], []
    for entry in sorted(listing, key=lambda item: item.name):
        if not entry.is_dir:
            continue
        path = os.path.join(directory, entry.name)
        if not exists.run(os.path.join(path, MAIN_FILE)).value:
            skipped.append(entry.name)
            continue
        candidate = Candidate(entry.name, path, unsafe=is_unsafe_folder(entry.name))
        try:
            raw = _read_settings(acts, path)
            candidate.settings = raw
            candidate.manifest = validate(raw.get('module', {}), ModuleManifest, where='[module]')
            candidate.tool_timeouts = tool_timeouts_of(raw)
            source = candidate.manifest.name if candidate.manifest.name is not None else entry.name
            candidate.name = canonical_name(source, 'имя модуля' if candidate.manifest.name is not None
                                            else 'имя папки модуля (секции [module].name нет)')
            for dependency in candidate.manifest.requires_modules:
                canonical_name(dependency, f'имя зависимости модуля «{candidate.name}»')
        except (ValidationError, ValueError, _NameError) as error:
            candidate.problem = str(error)
            if candidate.name is None:
                candidate.name = entry.name
        candidates.append(candidate)
    return candidates, skipped


def resolve_collisions(candidates, table):
    """Коллизии канонических имён (арх 060): остаётся один по порядку «критический > приоритет > перечень хешей
    есть > имя папки»; вернуть `(победители по имени, проигравшие: (кандидат, текст), фатальные тексты)`."""
    groups = {}
    for candidate in candidates:
        if candidate.problem is None:
            groups.setdefault(candidate.name, []).append(candidate)
    winners, losers, fatal = {}, [], []
    for name, group in groups.items():
        if len(group) == 1:
            winners[name] = group[0]
            continue
        entry = table.entry(name)

        def rank(candidate):
            return (not entry.critical, -candidate.priority, entry.files is None, candidate.folder_name.casefold())
        group.sort(key=rank)
        winner = group[0]
        winners[name] = winner
        others = ', '.join(c.folder_name for c in group[1:])
        text = (f'коллизия имени «{name}»: папки {", ".join(c.folder_name for c in group)}; остаётся '
                f'{winner.folder_name}, не грузятся {others}')
        if entry.critical and len(group) >= 2:
            # Табель — по имени, значит все участники коллизии «критические»: ≥2 критических — критическая ошибка.
            fatal.append(text)
        for loser in group[1:]:
            losers.append((loser, text))
    return winners, losers, fatal


def check_infinite_priority(candidates):
    """Гейт единственности `inf` (арх 060): второй бесконечный — проблема у всех бесконечных."""
    infinite = [c for c in candidates if c.problem is None and math.isinf(c.priority) and c.priority > 0]
    if len(infinite) > 1:
        names = ', '.join(c.name for c in infinite)
        for candidate in infinite:
            candidate.problem = f'приоритет inf у нескольких модулей ({names}): такой модуль в системе один'
    return infinite
