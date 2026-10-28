# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.crypto.facade — общая точка шифрования: гейт стоимости вывода ключа
и контракт схемы.

Число раундов вывода ключа берётся из файла (RAR5 и WinZip: 2^count из
заголовка; 7z: цикл SHA-256 той же формы). Это вход от врага: count — дешёвое
число, вывод ключа — дорогая неделимая операция. Поэтому платим за оценку до
запуска: списали по 2^count — и если count задран, паника до первой итерации.
Не порог, а форма: честный count почти бесплатен, задранный убивает сам.
"""

import hmac

from ..exceptions import BadPassword, CorruptArchive
from ..veg import own_creature


# Показатель, до которого вывод ключа не жжёт серотонин (честный путь бесплатен).
# WinRAR по умолчанию ставит 2^15, WinZip — меньше; берём 2^16 с запасом.
_KDF_REASONABLE_POW = 16

# 2^64 итераций недостижимо за время жизни вселенной: выше — без вычислений.
_COUNT_POW_CEILING = 64


def kdf_gate(creature, count_pow, op="kdf", reasonable_pow=_KDF_REASONABLE_POW,
             cost_per_iter=1):
    """Оплатить стоимость вывода ключа до его запуска.

    count_pow — показатель числа итераций (итераций = 2^count_pow) из заголовка.
    Списывается max(2^count_pow − 2^reasonable_pow, 0) × cost_per_iter.

    cost_per_iter — цена одной итерации в единицах серотонина. Итерация PBKDF2
    стоит порядка микросекунды; цена 1 пропустила бы около 2^28 итераций, то есть
    минуты работы. Форматы, где count приходит из файла, поднимают цену так, чтобы
    смерть наступала на единицах секунд.

    Вывод ключа неделим (внутрь итераций каплю не вставишь), поэтому оплачивается
    целиком авансом.
    """
    creature = own_creature(creature)
    creature.stress(1, op)
    if count_pow < 0:
        raise CorruptArchive("negative KDF iteration exponent: {0}".format(count_pow))

    # Расчёт цены сам не должен стать бомбой: 1 << 10^7 — число на мегабайты.
    # Сначала сравниваем сам показатель, сдвиг считаем только для вменяемого.
    # Цена 2^64 итераций выжигает любой запас при любом множителе; отказ ниже —
    # последний рубеж на случай дыры в учёте, а не порог вместо гормона.
    if count_pow > _COUNT_POW_CEILING:
        creature.stress_field(1 << _COUNT_POW_CEILING, op)
        raise CorruptArchive(
            "KDF iteration exponent {0} is beyond any feasible value".format(count_pow))

    if count_pow <= reasonable_pow:
        charge = 0
    else:
        charge = ((1 << count_pow) - (1 << reasonable_pow)) * cost_per_iter

    if charge:
        creature.stress_field(charge, op)


class CryptoScheme:
    """Контракт схемы шифрования формата (ZipCrypto, WinZip-AES, 7z-AES).

      derive_key   — вывести ключ из пароля и параметров заголовка (сначала через
                     kdf_gate), при наличии сверить значение проверки пароля;
      make_filter  — вернуть фильтр расшифровки для начала цепочки.
    """

    name = "crypto-scheme"

    def derive_key(self, password, kdf_params, creature=None):
        raise NotImplementedError

    def make_filter(self, key, iv=None, creature=None):
        """Вернуть Filter, расшифровывающий поток (первый в цепочке)."""
        raise NotImplementedError

    @staticmethod
    def verify_password(check_actual, check_expected):
        """Сверка значения проверки пароля в постоянном времени (не «==»), чтобы
        не течь по времени. Несовпадение → BadPassword."""
        if not hmac.compare_digest(bytes(check_actual), bytes(check_expected)):
            raise BadPassword("wrong password (password check value mismatch)")
