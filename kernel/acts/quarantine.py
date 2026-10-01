# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`QuarantineStore` — карантин модуля с помощником талонов (арх 041 §5; навык `acts-manager` §6).

По одному на модуль; словарь «ключ → значение любого типа» на `ConcurrentDict` слоя 006 (пишут и читают
равноправно, менеджер не квантует). Доступен только телам актов своего модуля — ссылку подставляет конвейер.
Талон — случайное значение достаточной битности (128 бит от генератора случайности ядра), непрозрачное:
обратный маппинг «талон → объект» живёт только здесь, талон привязан к идентичности вызывающего, чужой
талон отвергается.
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

    @property
    def module(self):
        return self._module

    @staticmethod
    def _identity():
        return current_identity()          # та же идентичность, под которой менеджер держит сам карантин

    def issue_talon(self, value):
        """Положить `value` под новый случайный талон, привязанный к идентичности вызывающего; вернуть талон."""
        identity = self._identity()
        while True:
            talon = self._entropy(TALON_BYTES).hex()
            if self._talons.try_add(talon, (identity, value)):
                return talon

    def _lookup(self, talon):
        found, record = self._talons.try_get(talon)
        if not found:
            raise TalonError(f'талон «{talon}» карантину «{self._module}» неизвестен или погашен')
        identity, value = record
        if identity != self._identity():
            # Чужой талон: отказ без раскрытия, существует ли он (арх 041 §5, второй пояс).
            raise TalonError(f'талон «{talon}» карантину «{self._module}» неизвестен или погашен')
        return value

    def by_talon(self, talon):
        """Объект по талону; чужой или неизвестный талон — `TalonError`."""
        if not isinstance(talon, str):
            raise TalonError(f'талон — строка, получено {type(talon).__name__}')
        return self._lookup(talon)

    def revoke_talon(self, talon):
        """Забрать объект по талону и погасить талон."""
        value = self.by_talon(talon)
        self._talons.try_remove(talon)
        return value

    def talon_count(self):
        return self._talons.size()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'module': self._module, 'talons': self._talons.size()})
        return snapshot
