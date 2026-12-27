# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поток байтов между звеньями (ТЗ байтового потока, §1).

⚠ ЭТОТ ФАЙЛ ЗАМЕНИЛ СОБОЙ ВИДЫ ЗНАЧЕНИЙ И ИХ СВЕРКУ.

По конвейеру течёт последовательность байтов - и всё. Ни видов, ни сверки, ни
конверсии на уровне движка: вход команды байты, выход команды байты,
диагностический выход тоже байты.

Отменено это по двум доводам, и второй важнее первого.

Первый, очевидный: двоичное не проходило. `wc -c картинка.png` отказывал там,
где настоящая отвечает числом, а `tar | gzip` не собирался вовсе. В настоящей
оболочке труба - поток байтов, и типов там нет.

⚠ Второй: сверка видов была ПРОТЕЧКОЙ ЗНАНИЯ В ДВИЖОК. Он не должен знать, что
делают команды - это мы проверяли. Но он знал большее: что бывают виды, какие
с какими совместимы, что текст превращается в байты. Это знание о СОДЕРЖАНИИ
данных, а не о форме, и его здесь быть не должно.

Убрав сверку, движок стал чище, а не только совместимее.

## Подсказка типа

Рядом с байтами едет необязательная подсказка - строка вроде `image/png`.
Модель та же, что у передаваемых данных где угодно: байты плюс указание типа.

⚠ Движок подсказку НЕ ТОЛКУЕТ. Он переносит её от звена к звену и не смотрит
внутрь: для него это непрозрачное значение.

    команда не сказала ничего   подсказка идёт дальше как есть
    команда назвала свою        она заменяет прежнюю
    команда сказала «не знаю»   подсказка снимается

Признак того, что это не типизация через заднюю дверь: **выкинь подсказку - и
всё работает**. Конвейер сойдётся, команды отработают, изменится лишь то, что
знающие о ней команды не узнают своё. У видов такого признака не было: убери
их - и сверка разваливалась.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .lexer import LexError

class StreamError(LexError):
    """Отказ движка на стыке звеньев. Кода завершения не имеет (§6.5).

    ⚠ Остался от прежней сверки видов, но повод у него теперь другой и
    единственный: подстановка вернула байты, которые не разбираются как текст,
    а встроить их надо в командную строку. Сверять соседей больше нечего.
    """


#: Единственная кодировка, которой пользуется движок.
#:
#: ⚠ Она нужна ему ровно в двух местах: строка команды (текст по природе) и
#: результат подстановки, который в эту строку встраивается. Данные движок не
#: декодирует нигде.
ENCODING = "utf-8"


@dataclass(frozen=True)
class LinkStatus:
    """Outcome of one command, independent of whether it produced any bytes."""

    command: str
    code: int
    kind: str  # success, negative, error, fatal


@dataclass(frozen=True)
class Stream:
    """Байты плюс необязательная подсказка типа.

    ⚠ `data` - всегда `bytes`. Ни текста, ни списков, ни чисел: то, что для
    команды список имён, для конвейера - байты, разделённые переводом строки.
    """

    data: bytes = b""
    hint: str | None = None
    present: bool = True
    producer: LinkStatus | None = None
    fault: LinkStatus | None = None

    @property
    def complete(self) -> bool:
        return self.fault is None

    def after(self, source: "Stream", status: LinkStatus) -> "Stream":
        """Retain the first failed producer through any number of later filters."""
        failure = status if status.kind in ("error", "fatal") else None
        return replace(self, producer=status, fault=source.fault or self.fault or failure)

    def redirected(self) -> "Stream":
        return replace(self, data=b"", hint=None, present=False)

    @staticmethod
    def nothing() -> "Stream":
        """Пустой поток - им начинается конвейер."""
        return Stream(present=False)

    def with_hint(self, hint: str | None, said: bool) -> "Stream":
        """Перенести подсказку по правилу §1.3.

        `said` - сказала ли команда что-нибудь о типе. Если не сказала,
        прежняя подсказка едет дальше; сказала - заменяет; сказала «не знаю»
        (`hint=None` при `said=True`) - снимает.
        """
        return replace(self, hint=hint) if said else self


def join(first: Stream, second: Stream) -> Stream:
    """Склеить два потока.

    ⚠ На этом стоит `2>&1`: слияние диагностики с основным выходом - простая
    склейка байтов, а не особый случай с проверкой, текстовый ли выход.
    Прежде такая склейка требовала, чтобы оба были текстом, и отказывала на
    картинке.
    """
    return Stream(first.data + second.data, first.hint or second.hint,
                  first.present or second.present, second.producer or first.producer,
                  first.fault or second.fault)


def as_bytes(value: object) -> bytes:
    """Привести к байтам то, что команда отдала.

    ⚠ Удобство для авторов команд, а НЕ конверсия видов: команда, написавшая
    строку, имела в виду её байты в единственной кодировке. Движок при этом не
    решает, чем были данные, - он лишь принимает две записи одного и того же.
    """
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if value is None:
        return b""
    if isinstance(value, str):
        return value.encode(ENCODING)
    raise TypeError(
        "команда отдала не байты и не строку: "
        f"{type(value).__name__}. Отдавайте bytes или str"
    )
