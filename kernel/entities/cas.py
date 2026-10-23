# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`, решения архитектора 23.10): исход операций семейства `cas_` и
проверка ожидаемого поколения.

Двери ядра `kernel_cas_<операция>_<класс>` и методы живых объектов `cas_<операция>_<класс>` первым аргументом берут
поколение того объекта, который меняют (лента — поколение ленты, сообщение — поколение сообщения). Отказ — штатный
исход, не ошибка: ничего не тронуто, событий нет, в исходе — текущее поколение для повтора без лишнего чтения. Цикл
«прочитал → решил → CAS → не вышло — перечитал» пишет вызывающий."""
import dataclasses

__all__ = ('CasOutcome', 'check_expected_generation')


@dataclasses.dataclass(frozen=True, slots=True)
class CasOutcome:
    """Исход CAS: `applied` — применено ли; `result` — то, что вернула бы обычная дверь (при отказе — `None`);
    `generation` — поколение объекта после операции (при отказе — текущее). `bool(исход) == applied`."""
    applied: bool
    result: object
    generation: int

    def __bool__(self):
        return self.applied


def check_expected_generation(expected):
    """Ожидаемое поколение — целое (`bool` — не поколение); иначе `TypeError`."""
    if not isinstance(expected, int) or isinstance(expected, bool):
        raise TypeError(f'ожидаемое поколение — int (поколение объекта, который меняешь), получено {expected!r}')
