# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Record` — помеченный кортеж, элементарная структура базового слоя (заход 1.11а; `design_structural_serialization.md` §1).

Запись — метка (неотрицательное целое) и кортеж полей. Базовый слой укладывает её как коллекцию
(`[u16 0x0022][vint метка][vint число полей][поля…]`) и не знает, что метка значит: виды структур системы (мета,
чанки, сообщения) — реестр структурного слоя `kernel/serialization/structural/`. Запись отличима от кортежа
с тем же содержимым по типу, поэтому структурной записи не нужны маркеры в данных.
"""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class Record:
    label: int
    fields: tuple

    def __post_init__(self):
        if type(self.label) is not int or self.label < 0:
            raise ValueError(f'метка записи — неотрицательное целое, получено {self.label!r}')
        if type(self.fields) is not tuple:
            raise TypeError(f'поля записи — кортеж, получено {type(self.fields).__name__}')
