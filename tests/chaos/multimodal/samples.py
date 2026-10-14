# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образцы эффекторов для chaos-тестов мультимодальности: внешний код шумит в stdout воркера (`print`, сырая запись в
дескриптор 1, байты, похожие на начало блока 078). Модуль импортируется по имени и в воркере пула; внешний мир здесь —
только помощниками `tests/_support/world.py`: это код эффекторов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.multimodal import SingleShotSession
from kernel.serialization import format as fmt
from tests._support import world

#: Опознавательная строка шума: по ней видно, что шум дошёл до stderr воркера, а не пропал.
NOISE_MARK = 'ШУМ-ВНЕШНЕГО-КОДА-1992-09-05'


def make_noise():
    """Шум внешнего кода в stdout: строка `print`, сырые байты не UTF-8 и заготовка, неотличимая от начала блока 078
    (будь stdout каналом протокола, пул принял бы её за ответ воркера)."""
    print(NOISE_MARK)
    world.flush_stdout()
    world.write_fd(1, b'\xff\xfe\x00' + NOISE_MARK.encode('utf-8') + b'\r\n')
    world.write_fd(1, fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + b'\xff' * 32)


class Noisy(SingleShotSession):
    """Шумит и честно отвечает: pid исполнителя в ответе."""

    def process(self, input, parameters):
        make_noise()
        return {'value': world.getpid()}


class NoisyThenCrash(SingleShotSession):
    """Шумит и умирает: шум обязан попасть в хвост stderr мёртвого воркера, в текст ошибки."""

    def process(self, input, parameters):
        make_noise()
        world.exit_now(9)


class Plain(SingleShotSession):
    def process(self, input, parameters):
        return {'value': world.getpid()}
