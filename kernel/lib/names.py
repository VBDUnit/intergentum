# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентификаторы системы — одна проверка формы на ядро (ревизия 1.1–1.10, этап 10; арх 044 §2 имя тула; арх 042 §3
и каталог 042_builtin §0 имя утверждения; арх 060 «Имя модуля» — casefold при сравнении).

Общая часть: непустая строка, латиница, цифры и «_», не с цифры; возвращается casefold. Специфика компонента
(префикс `kernel_` у тулов, сегменты и позитивная форма у утверждений) — поверх, в гейтах компонента.
"""

#: Ядерный префикс имён (арх 040 §5.1, арх 044 §2, арх 060 «Имена»): функции ядра, глобальные переменные ядра,
#: операции с производными событиями; модулям такие имена запрещены. Сравнение — после casefold.
KERNEL_PREFIX = 'kernel_'


def check_identifier(name, error_class, what):
    """Проверить идентификатор и вернуть его casefold; нарушение — `error_class` с текстом про `what`."""
    if not isinstance(name, str) or not name:
        raise error_class(f'{what} — непустая строка, получено {name!r}')
    key = name.casefold()
    if key[0].isdigit() or not key.isascii() or not all(char.isalnum() or char == '_' for char in key):
        raise error_class(f'{what} «{name}» не по канону: латиница, цифры и «_», не с цифры')
    return key


#: Формы слова «kernel», которые человек не всегда различает глазом (вердикт архитектора, ТЗ 1.13 §1 п.13):
#: само слово и его опечаточные перестановки. Сравнение — после casefold и срезания `_` по краям.
KERNEL_WORD = 'kernel'
KERNEL_LOOKALIKES = frozenset((KERNEL_WORD, 'kenrel', 'kernle', 'kerenl', 'krenel', 'kernal', 'kermel'))


def check_not_kernel_name(name, error_class, what):
    """Гейт «имя не выдаёт себя за ядро» (ТЗ 1.13 §1 п.13): после приведения к нижнему регистру и срезания всех
    `_` по краям имя не равно `kernel` (и его опечаточным формам) и не начинается с `kernel_`. Так рукописная
    проверка «ядро — это когда в строке есть kernel» ни одному модулю, тулу или утверждению не достаётся. Вернуть
    имя как есть."""
    if not isinstance(name, str):
        raise error_class(f'{what} — строка, получено {type(name).__name__}')
    core = name.casefold().strip('_')
    for word in KERNEL_LOOKALIKES:
        if core == word or core.startswith(word + '_'):
            raise error_class(f'{what} «{name}»: имена, выдающие себя за ядро («kernel» в любом написании, с '
                              f'подчёркиваниями по краям или как префикс), запрещены — ядро не модуль')
    return name
