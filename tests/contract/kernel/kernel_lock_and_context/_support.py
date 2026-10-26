# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов ядра: ядро «в одиночестве» на каждый тест, boot-лог в память, кванты малые.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""

import os

from kernel.kernel import Kernel
from kernel.settings import KernelSettings
from tests._support import world
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase





#: Порог сторожа долгого удержания `KernelLock` в тестах, секунды (физика — в `settings`).
TEST_LONG_HOLD_THRESHOLD = 1.0


#: Главный ключ защищённых настроек у тестов — во временном каталоге процесса, не рядом с `kernel_table.toml`
#: (умолчание системы): модуль с секретом в настройках (у инференса токены провайдеров размечены секретами) иначе
#: создал бы ключ в корне репозитория. Тесты ключа задают свой путь явно.
TEST_KEY_PATH = os.path.join(world.temp_root(), f'fmaos-test-local-{world.getpid()}.bin')


def settings(**overrides):
    """Настройки ядра теста. Порог долгого удержания замка — 1 с, не умолчание канона (0,15 с): сторож меряет стенные
    часы и видит время, когда поток снят с процессора или стоит в паузе сборщика мусора. В процессе полного прогона
    (1756 тестов, тысячи ядер) сборка второго поколения останавливает поток на 150–210 мс, и пауза приходится на
    любую микросекундную операцию — замер 1.15б: регистрация встроенного утверждения при сборке ядра идёт 0,3 мс
    (p99 < 1 мс), а сторож ловил её на 158–207 мс в трёх тестах разных пакетов на 3.13 и 3.13t. Порог в 1 с выше любой
    измеренной паузы (стенд на куче в сотню тысяч объектов — до 633 мс) и ниже любого честного зависания; время под
    замком стенды меряют сами. Тесты самого сторожа задают свой порог явно (`long_hold_threshold=`). Строгий режим ошибок включён: тесты
    исполняются в нём (арх 080 §2), обычный режим тест просит явно (`strict_errors=False`)."""
    values = dict(lock_quantum=QUANTUM, long_hold_threshold=TEST_LONG_HOLD_THRESHOLD, strict_errors=True,
                  protected_settings_key_path=TEST_KEY_PATH)
    values.update(overrides)
    return KernelSettings(**values)


class _KernelMixin:
    def make_kernel(self, **kwargs):
        """Ядро на тест; гасится в cleanup — второе живое ядро в процессе запрещено."""
        kwargs.setdefault('settings', settings())
        kernel = Kernel(**kwargs)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        return kernel


class KernelContractCase(_KernelMixin, SyncContractCase):
    pass


class KernelAsyncContractCase(_KernelMixin, SyncAsyncContractCase):
    pass
