# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ProviderContext` — то, что получает провайдер поиска первым аргументом `search(ctx, query)` (арх search,
справблок §2; ТЗ §1.3). Это НЕ `ModuleContext`: провайдер — доверенный код из `providers/` модуля или из `.search/`
чужого модуля, и с системой он говорит только через API, которое даёт потребитель (навык `modules` §11).

Что даёт:
- `run_act_async(имя, *аргументы)` — вызов акта внешнего взаимодействия по имени (`041`); весь ввод-вывод провайдера —
  только так (арх §10). Возвращает значение акта (`ActOutcome.value`). Акта нет — `ActNotRegisteredError` (ядро:
  «не загружен модуль-поставщик?»); ответ мира — `OSError` и наследники.
- `settings` — копия секции `[providers.<имя>]` настроек модуля (словарь; нет секции — пустой).
- `limits` — потолки `[limits]` (`preview_max_bytes`, `query_max_chars`), только чтение.
- `http` — общие сведения HTTP модуля `[http]` (`user_agent`, `max_redirects`), только чтение.
- `secret_async(*путь)` — секрет из защищённых настроек по пути внутри `[providers.<имя>]` (ключи API): значение или
  `None`. Отдавать его — только секретным аргументом акта (заголовки `net.http_client.request`).
- `text_chunk`, `binary_chunk`, `item` — фабрики чанков и пункта выдачи (классы модуля провайдеру не импортировать:
  файл из `.search/` чужого модуля импортом модуля поиска нарушил бы запрет прямых связей между модулями).
- `refused(причина)` — исключение «отказ с понятной причиной» (`raise ctx.refused('…')`).

Логики оповещений у провайдера нет: он бросает исключение, оповещает модуль (справблок §2)."""
import copy
import dataclasses

from kernel.acts import SYNC
from kernel.entities.chunks import TextChunk
from modules.search import state
from modules.search.types import ProviderRefusedError, SearchResultItem


@dataclasses.dataclass(frozen=True)
class ProviderLimits:
    preview_max_bytes: int
    query_max_chars: int


@dataclasses.dataclass(frozen=True)
class ProviderHttp:
    user_agent: str
    max_redirects: int


class ProviderContext:
    """Контекст одного вызова провайдера (создаётся на каждый поиск: настройки — текущие)."""

    __slots__ = ('_name', '_settings', '_limits', '_http')

    def __init__(self, name):
        settings = state.SETTINGS
        self._name = name
        self._settings = copy.deepcopy(settings.providers.get(name, {}))
        self._limits = ProviderLimits(settings.limits.preview_max_bytes, settings.limits.query_max_chars)
        self._http = ProviderHttp(settings.http.user_agent, settings.http.max_redirects)

    @property
    def name(self):
        """Имя провайдера (имя файла без `.py`)."""
        return self._name

    @property
    def settings(self):
        return self._settings

    @property
    def limits(self):
        return self._limits

    @property
    def http(self):
        return self._http

    async def run_act_async(self, name, *args, hints=()):
        act = state.CTX.kernel_get_act_atomic(name)
        if act.sync == SYNC:
            return act.run(*args, hints=hints).value
        return (await act.run_async(*args, hints=hints)).value

    async def secret_async(self, *path):
        found, value = await state.CTX.kernel_get_settings_secret_async(('providers', self._name) + tuple(path))
        return value if found and value else None

    @staticmethod
    def text_chunk(text):
        return TextChunk(text)

    @staticmethod
    def binary_chunk(data, *, type_hint=None, extension='bin'):
        """Байты, родившиеся в памяти (ответ сети), — чанком; содержимое файлов так не читают (pitfalls §0в)."""
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=type_hint, extension=extension)

    @staticmethod
    def item(url, chunks=(), *, rank=None, extra=None):
        return SearchResultItem(url, tuple(chunks), rank, dict(extra or {}))

    @staticmethod
    def refused(reason):
        return ProviderRefusedError(reason)
