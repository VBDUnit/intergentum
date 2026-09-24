# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Собственный генератор случайности для идентификаторов (арх 005, вердикт v26.53-z).

Генерация id — НЕ внешнее взаимодействие: зерно берётся один раз за жизнь процесса (поставщик
`kernel/acts/builtin/sys_random.py`, в заходе 1.5 — атомарный акт `sys.random.bytes`, плюс pid и тики
монотонных часов), дальше — быстрый PRNG, потокобезопасно. Алгоритм — xoshiro256** (Blackman, Vigna):
256 бит состояния, период 2^256−1, четыре сдвига и умножение на шаг — не криптостойкий, и не должен быть:
нужен разброс, а не секретность; страховка от коллизий — проверка при вливании снимка (005).

Многопоточность: состояние под `sync.Lock` — четыре слова состояния меняются вместе, без замка на
свободно-поточной сборке два потока порвали бы их пополам и выдали одинаковые числа.
"""
from kernel.acts.builtin import sys_random
from sync.base import LEVEL_META
from sync.locks import Lock

_MASK = (1 << 64) - 1
#: Байт зерна: 32 = четыре 64-битных слова состояния целиком.
SEED_BYTES = 32
#: Метка поставщика энтропии до ядра: временное тело захода 2; с ядром — атомарный акт `sys.random.bytes`.
BUILTIN_ENTROPY_LABEL = 'builtin:sys_random'

#: Поставщик энтропии зерна — «сколько байт → байты». До старта менеджера актов — временное тело; менеджер
#: актов в `_start()` подставляет акт `sys.random.bytes` (затенение акта перенаправляет и зерно), в
#: `_shutdown()` — возвращает временное тело. Не глобальное состояние процесса «на всякий случай», а
#: единственная шея, через которую фабрика идентификаторов достаёт случайность (арх 005; 041_builtin).
_entropy_source = sys_random.seed_bytes
_entropy_label = BUILTIN_ENTROPY_LABEL


def set_entropy_source(provider, label):
    """Подставить поставщика энтропии зерна (зовёт менеджер актов); `label` — для диагностики."""
    if not callable(provider) or not isinstance(label, str) or not label:
        raise TypeError('поставщик энтропии — вызываемое «count → bytes» и непустая метка')
    global _entropy_source, _entropy_label
    _entropy_source = provider
    _entropy_label = label


def reset_entropy_source():
    """Вернуть временного поставщика захода 2 (ядро завершилось — акта больше нет)."""
    global _entropy_source, _entropy_label
    _entropy_source = sys_random.seed_bytes
    _entropy_label = BUILTIN_ENTROPY_LABEL


def entropy_source_label():
    return _entropy_label


def _rotl(value, bits):
    return ((value << bits) | (value >> (64 - bits))) & _MASK


def _splitmix64(state):
    """Разгон зерна в четыре слова (рекомендация авторов xoshiro): нулевое состояние невозможно."""
    words = []
    for _ in range(4):
        state = (state + 0x9E3779B97F4A7C15) & _MASK
        value = state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK
        words.append(value ^ (value >> 31))
    return words


class IdentifierRandom:
    """xoshiro256** под замком; `next_below(n)` — равномерное целое в `[0, n)` без смещения."""

    def __init__(self, seed=None, name='identifier-random'):
        if seed is None:
            entropy = int.from_bytes(_entropy_source(SEED_BYTES), 'little')
            pid, ticks = sys_random.seed_salt()
            # pid и тики — вторая и третья компоненты зерна по канону; XOR со сдвигом, чтобы не затирать энтропию.
            seed = entropy ^ (pid << 64) ^ (ticks << 128)
        self._state = _splitmix64(seed & ((1 << 256) - 1))
        #: Замок самого внутреннего уровня: под ним — четыре сложения, чужих замков нет.
        self._lock = Lock(name, level=LEVEL_META, floor_check=False)

    def _next_locked(self):
        s0, s1, s2, s3 = self._state
        result = (_rotl((s1 * 5) & _MASK, 7) * 9) & _MASK
        t = (s1 << 17) & _MASK
        s2 ^= s0
        s3 ^= s1
        s1 ^= s2
        s0 ^= s3
        s2 ^= t
        s3 = _rotl(s3, 45)
        self._state = [s0, s1, s2, s3]
        return result

    def next_u64(self):
        with self._lock.held(_always_actual):
            return self._next_locked()

    def next_below(self, bound):
        """Равномерно в `[0, bound)`: отбрасывание хвоста (rejection) вместо остатка — без смещения."""
        if bound <= 0:
            raise ValueError(f'граница должна быть положительной, получено {bound!r}')
        limit = (1 << 64) - ((1 << 64) % bound)
        with self._lock.held(_always_actual):
            while True:
                value = self._next_locked()
                if value < limit:
                    return value % bound

    def next_bytes(self, count):
        out = bytearray()
        with self._lock.held(_always_actual):
            while len(out) < count:
                out += self._next_locked().to_bytes(8, 'little')
        return bytes(out[:count])


def _always_actual():
    # Замок генератора держится наносекунды только этим классом; минимум для проверки — «процесс жив»,
    # а раз мы исполняемся — жив. Ожидание всё равно квантовано и не вечно по построению слоя.
    return True
