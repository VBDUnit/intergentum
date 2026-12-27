# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.exceptions — иерархия исключений.

Два непересекающихся мира ошибок, и вызывающий обязан их различать:

  * VegetativePanic — организм испугался: ресурсная защита оборвала процесс.
    Это не «файл плохой», а «стало страшно продолжать». По гормону:
        SerotoninExhausted — кончился запас работы (флуд, петля, перемол);
        CortisolCeiling    — пик одновременно живой памяти упёрся в потолок.

  * остальные ветки ArchiveError — что-то не так с данными или запросом:
    битые данные, неподдержанная возможность, пароль, опасный член при записи
    на диск. Обычные прикладные ошибки.

Бомба (паника), кривой файл (CorruptArchive) и попытка подмены при распаковке
(UnsafeMember) — три разных сигнала с разной реакцией, поэтому три разных типа.
Тексты сообщений — по-английски.
"""


class ArchiveError(Exception):
    """Корень всех ошибок библиотеки."""


class SnapshotUnavailable(ArchiveError):
    """The writer cannot produce an independent, complete snapshot in this state."""


# ---- ресурсная защита: организм испугался ---------------------------------

class VegetativePanic(ArchiveError):
    """Организм отказался продолжать из-за ресурсной тревоги.

    Несёт имя операции (`operation`) и гормон (`hormone`), на котором сломался:
    в логе читается не «ошибка», а «испугался на такой-то операции по такому-то
    гормону».
    """
    hormone = None  # задаётся в подклассах

    def __init__(self, operation, detail=""):
        self.operation = operation
        self.detail = detail
        msg = "{0}: panic during operation {1!r}".format(type(self).__name__, operation)
        if detail:
            msg += " ({0})".format(detail)
        super().__init__(msg)


class SerotoninExhausted(VegetativePanic):
    """Кончился серотонин — запас работы и терпимости к подозрительному.

    Ловит частоту (каждая операция стоит не меньше единицы), объём (вес
    операции) и упорство (цена растёт с номером операции). Кончился — поток
    операций или их суммарный вес вышли за границу честного.
    """
    hormone = "serotonin"


class CortisolCeiling(VegetativePanic):
    """Пик одновременно живой памяти упёрся в потолок.

    Не «сколько выделили за всё время», а «сколько держим прямо сейчас». Упёрлись —
    отказ до выделения, а не после.
    """
    hormone = "cortisol"


# ---- прикладные ошибки: что-то не так с данными или запросом -------------

class CorruptArchive(ArchiveError):
    """Данные архива повреждены или некорректны: обрыв, рассинхрон структуры,
    несошедшаяся контрольная сумма, невозможное значение поля. Виноват файл, а не
    испуг организма."""


class MemberNotFound(ArchiveError, KeyError):
    """В архиве нет члена с таким именем. Это и KeyError — как у zipfile, чтобы
    привычное `except KeyError` продолжало работать."""

    def __init__(self, name):
        self.name = name
        super().__init__("member not found: {0!r}".format(name))

    def __str__(self):
        return "member not found: {0!r}".format(self.name)


class UnsupportedFeature(ArchiveError):
    """Формат или возможность распознаны, но не реализованы (экзотический метод
    сжатия, произвольная программа RarVM). Контейнер читается, конкретный член —
    нет."""


class PasswordRequired(ArchiveError):
    """Нужен пароль, а он не дан (зашифрованный член или зашифрованные заголовки)."""


class BadPassword(ArchiveError):
    """Пароль дан, но не подошёл: не сошлась проверка пароля или контрольная сумма
    расшифрованного. Отдельно от CorruptArchive: файл может быть цел."""


class SafetyViolation(ArchiveError):
    """Нарушение безопасности при записи на диск: побег из каталога, ссылка,
    специмя, опасный тип члена. Правило о поступке, а не порог размера; действует
    только при выводе на диск."""


class UnsafeMember(SafetyViolation):
    """Член архива опасен для размещения на диске: побег из целевого каталога
    (traversal, абсолютный путь, буква диска, UNC), ссылка наружу, специмя
    Windows, NTFS ADS, RTL-override, небезопасный тип (устройство, fifo, сокет,
    setuid), коллизия имён.

    Несёт имя члена (`member`) и машиночитаемую причину (`reason`). При выдаче в
    память не возникает: `../../etc` в памяти — просто ключ.
    """

    def __init__(self, member, reason, detail=""):
        self.member = member
        self.reason = reason        # "traversal", "absolute", ...
        self.detail = detail
        msg = "unsafe member {0!r}: {1}".format(member, reason)
        if detail:
            msg += " ({0})".format(detail)
        super().__init__(msg)

