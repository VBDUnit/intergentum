# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`QuarantineStore` — карантин модуля с помощником талонов (арх 041 §5; навык `acts-manager` §6).

По одному на модуль; словарь «ключ → значение любого типа» на `ConcurrentDict` слоя 006 (пишут и читают
равноправно, менеджер не квантует). Доступен только телам актов своего модуля — ссылку подставляет конвейер.
Талон — случайное значение достаточной битности (128 бит от генератора случайности ядра), непрозрачное:
обратный маппинг «талон → объект» живёт только здесь, талон привязан к идентичности вызывающего, чужой
талон отвергается. У ПРИВАТНЫХ актов вызывающий по построению — их владелец (акт виден только его коду; модуль на
вершине стека — инициатор, не вызывающий), поэтому их талоны привязаны к владельцу: приватное тело получает тот же
карантин владельца (словарь общий с публичными актами — хранилище глобальных кладёт `open`, читает `get`), но через
представление владельца, где талоны выдаются и предъявляются от его имени. Талон наблюдения за файлами, выданный
менеджеру блоков при старте, обязан работать и когда блок создаёт модуль (заход 1.11а — диагноз по созданию
чанка-ссылки под идентичностью модуля).
"""
from kernel.action_context import current_identity
from kernel.acts.errors import TalonError
from sync.collections_concurrent import ConcurrentDict

#: Байт случайности на талон: 16 = 128 бит — перебор пространства талонов невозможен.
TALON_BYTES = 16


class QuarantineStore(ConcurrentDict):
    """Карантин модуля: ключ → живой объект; плюс помощник талонов «положи и получи талон / достань / забери»."""

    def __init__(self, module, entropy):
        super().__init__(f'acts.quarantine.{module}')
        self._module = module
        self._entropy = entropy
        self._talons = ConcurrentDict(f'acts.talons.{module}')
        self._owner_view = _OwnerView(self)

    @property
    def module(self):
        return self._module

    @staticmethod
    def _identity():
        return current_identity()          # та же идентичность, под которой менеджер держит сам карантин

    def owner_view(self):
        """Тот же карантин для приватных актов владельца: словарь общий, талоны — от имени владельца."""
        return self._owner_view

    def issue_talon(self, value, *, as_identity=None):
        """Положить `value` под новый случайный талон, привязанный к идентичности вызывающего; вернуть талон."""
        identity = as_identity if as_identity is not None else self._identity()
        while True:
            talon = self._entropy(TALON_BYTES).hex()
            if self._talons.try_add(talon, (identity, value)):
                return talon

    def _lookup(self, talon, as_identity=None):
        found, record = self._talons.try_get(talon)
        if not found:
            raise TalonError(f'талон «{talon}» карантину «{self._module}» неизвестен или погашен')
        identity, value = record
        if identity != (as_identity if as_identity is not None else self._identity()):
            # Чужой талон: отказ без раскрытия, существует ли он (арх 041 §5, второй пояс).
            raise TalonError(f'талон «{talon}» карантину «{self._module}» неизвестен или погашен')
        return value

    def by_talon(self, talon, *, as_identity=None):
        """Объект по талону; чужой или неизвестный талон — `TalonError`."""
        if not isinstance(talon, str):
            raise TalonError(f'талон — строка, получено {type(talon).__name__}')
        return self._lookup(talon, as_identity)

    def revoke_talon(self, talon, *, as_identity=None):
        """Забрать объект по талону и погасить талон."""
        value = self.by_talon(talon, as_identity=as_identity)
        self._talons.try_remove(talon)
        return value

    def talon_count(self):
        return self._talons.size()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'module': self._module, 'talons': self._talons.size()})
        return snapshot


class _OwnerView:
    """Представление карантина для ПРИВАТНЫХ актов владельца: тот же словарь и те же талоны, но талоны выдаются и
    предъявляются от имени владельца, а не инициатора на стеке. Всё остальное — делегирование хранилищу."""

    __slots__ = ('_store',)

    def __init__(self, store):
        self._store = store

    def __getattr__(self, name):
        return getattr(self._store, name)

    def issue_talon(self, value):
        return self._store.issue_talon(value, as_identity=self._store.module)

    def by_talon(self, talon):
        return self._store.by_talon(talon, as_identity=self._store.module)

    def revoke_talon(self, talon):
        return self._store.revoke_talon(talon, as_identity=self._store.module)
