# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень провайдеров поиска (арх search §4, справблок §1–§2; ТЗ §1.3).

Откуда: `providers/` самого модуля (стоковые) и `.search/` в папке КАЖДОГО загруженного модуля (файловая конвенция
субпапок, 060). Пути модулей — у менеджера модулей (`kernel_get_modules_atomic(STATE_LOADED)`), не обход диска: папка
может принадлежать модулю, который система сознательно не загрузила. Перечень файлов — актом `fs.dir.list_async`;
файл провайдера — `*.py` без ведущего подчёркивания (подчёркивание — служебный файл рядом).

Когда: по событию «все модули загружены» (вердикт модулей: в `init` на соседей не смотрят; ТЗ §1.3). Горячей
загрузки модулей нет — перечень собирается один раз; смена состава — перезапуск.

Как: файл грузится по пути (`importlib.util`; решение архитектора 20.10 — код служебных подпапок модулей грузится по
пути, сам файл проходит линтер). Провайдер = модуль с `async def search(ctx, query)`; опционально `accepts` (кортеж
типов чанков запроса; нет — `("text/plain",)`) и `DESCRIPTION`. Не грузится или нет `async def search` —
WARNING `search.provider_invalid` и пропуск. Имя провайдера — имя файла без `.py` (casefold); одно имя из нескольких
мест — каждый адресуется «модуль: имя», INFO `search.name_collision`, голое имя неоднозначно."""
import dataclasses
import importlib.util
import inspect
import itertools
import os

from kernel.acts import names as act_names
from kernel.modules.model import STATE_LOADED
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.search import state
from modules.search.types import DEFAULT_ACCEPTS, ProviderNotFoundError

MODULE = 'search'
#: Стоковые провайдеры — подпапка самого модуля (концепт «Откуда берутся провайдеры»).
OWN_FOLDER = 'providers'
#: Провайдеры чужих модулей — служебная подпапка по конвенции 060.
FOREIGN_FOLDER = '.search'
SUFFIX = '.py'
SERVICE_PREFIX = '_'
#: Разделитель квалифицированного имени «модуль: имя» (концепт: «источник: имя»).
QUALIFIER = ':'
_LIST = act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME)
#: Имена модулей питона для файлов провайдеров — свои у каждой загрузки (файл грузится не пакетом модуля).
_LOADED = itertools.count(1)


@dataclasses.dataclass(frozen=True)
class ProviderEntry:
    name: str           # имя файла без `.py`, casefold
    module: str         # модуль, привёзший файл
    path: str
    search: object      # `async def search(ctx, query)`
    accepts: tuple
    description: str
    qualified: bool     # имя есть в нескольких местах — адресуется только «модуль: имя»

    @property
    def address(self):
        """Как провайдера называть: голое имя или «модуль: имя» при совпадении."""
        return f'{self.module}{QUALIFIER} {self.name}' if self.qualified else self.name


def _invalid(module, path, reason):
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'search.provider_invalid',
                                   {'module': module, 'file': os.path.basename(path), 'reason': reason})


async def _files(folder):
    """Файлы провайдеров в папке по алфавиту (нет папки — пусто)."""
    try:
        entries = (await state.CTX.kernel_get_act_atomic(_LIST).run_async(folder)).value
    except (FileNotFoundError, NotADirectoryError):
        return ()
    return tuple(os.path.join(folder, entry.name) for entry in sorted(entries, key=lambda item: item.name)
                 if entry.is_file and entry.name.endswith(SUFFIX) and not entry.name.startswith(SERVICE_PREFIX))


def _load(module, path):
    """Файл → запись провайдера, либо `None` (оповещение `search.provider_invalid` уже ушло)."""
    name = os.path.basename(path)[:-len(SUFFIX)].casefold()
    spec = importlib.util.spec_from_file_location(f'search_provider_{next(_LOADED)}_{name}', path)
    if spec is None or spec.loader is None:
        _invalid(module, path, 'the file cannot be loaded as Python code')
        return None
    loaded = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(loaded)
    except Exception as error:      # noqa: BLE001 — чужой код на границе конвенции субпапок: любая поломка его
        # импорта — «провайдер не годится», доклад оператору и пропуск (арх §14а), а не падение всего перечня.
        _invalid(module, path, f'import failed: {type(error).__name__}: {error}')
        return None
    search = getattr(loaded, 'search', None)
    if not inspect.iscoroutinefunction(search):
        _invalid(module, path, 'no `async def search(ctx, query)` in the file')
        return None
    accepts = getattr(loaded, 'accepts', DEFAULT_ACCEPTS)
    if (not isinstance(accepts, (tuple, list)) or not accepts
            or not all(isinstance(kind, str) and kind.strip() for kind in accepts)):
        _invalid(module, path, f'`accepts` must be a non-empty tuple of type names, got {accepts!r}')
        return None
    description = getattr(loaded, 'DESCRIPTION', '')
    if not isinstance(description, str):
        _invalid(module, path, f'`DESCRIPTION` must be a string, got {type(description).__name__}')
        return None
    return ProviderEntry(name, module, path, search, tuple(kind.strip().casefold() for kind in accepts),
                         description, False)


def folders():
    """Папки с провайдерами: `(модуль, папка)` — сначала свои стоковые, затем `.search/` модулей в порядке загрузки."""
    ctx = state.CTX
    found = [(MODULE, os.path.join(ctx.kernel_get_module_info_atomic(MODULE).path, OWN_FOLDER))]
    for info in ctx.kernel_get_modules_atomic(STATE_LOADED):
        found.append((info.name, os.path.join(info.path, FOREIGN_FOLDER)))
    return tuple(found)


def compose(entries):
    """Коллизии имён: имя в нескольких местах — каждый квалифицирован, оповещение INFO одно на имя."""
    by_name = {}
    for entry in entries:
        by_name.setdefault(entry.name, []).append(entry)
    out = []
    for entry in entries:
        same = by_name[entry.name]
        out.append(dataclasses.replace(entry, qualified=True) if len(same) > 1 else entry)
    for name, same in by_name.items():
        if len(same) > 1:
            state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'search.name_collision',
                                           {'name': name, 'modules': [entry.module for entry in same]})
    return tuple(out)


async def scan_async():
    """Собрать перечень и подменить его целиком; признак «собран» взводится в любом исходе."""
    try:
        entries = []
        for module, folder in folders():
            for path in await _files(folder):
                entry = _load(module, path)
                if entry is not None:
                    entries.append(entry)
        state.PROVIDERS = compose(entries)
    finally:
        state.READY.set()


def _normal(text):
    """Имя для сравнения: без регистра, «модуль:имя» и «модуль: имя» — одно и то же."""
    module, colon, name = text.partition(QUALIFIER)
    if not colon:
        return text.strip().casefold()
    return f'{module.strip().casefold()}{QUALIFIER} {name.strip().casefold()}'


def find(name):
    """Запись провайдера по имени — голому (если оно не в коллизии) или «модуль: имя»."""
    entries = state.PROVIDERS
    wanted = _normal(name)
    for entry in entries:
        if _normal(entry.address) == wanted or _normal(f'{entry.module}{QUALIFIER}{entry.name}') == wanted:
            return entry
    names = ', '.join(entry.address for entry in entries) or '—'
    clashing = [entry.address for entry in entries if entry.qualified and entry.name == wanted]
    if clashing:
        raise ProviderNotFoundError('provider_ambiguous', f'search provider name {name!r} is ambiguous: '
                                                          f'{", ".join(clashing)}', name=name, names=', '.join(clashing))
    raise ProviderNotFoundError('provider_not_found', f'no search provider {name!r} (available: {names})',
                                name=name, names=names)


def listing():
    """`[(имя для адресации, модуль, путь)]` — для `search_list_providers`."""
    return [(entry.address, entry.module, entry.path) for entry in state.PROVIDERS]
