# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Собственный генератор случайности ядра (арх 005, вердикт v26.53-z).

Генерация id — НЕ внешнее взаимодействие: зерно берётся один раз за жизнь процесса при первом обращении
после старта ядра — актами `sys.random.bytes`, `sys.pid` и `sys.time.monotonic` через дверь
`kernel/system_acts.py`; до старта ядра генератора нет (обращение — диагностируемая ошибка). Дальше —
быстрый PRNG, потокобезопасно. Тот же процессный генератор даёт непрозрачные талоны карантина актов (041 §5). Алгоритм — xoshiro256** (Blackman, Vigna):
256 бит состояния, период 2^256−1, четыре сдвига и умножение на шаг — не криптостойкий, и не должен быть:
нужен разброс, а не секретность; страховка от коллизий — проверка при вливании снимка (005).

Многопоточность: состояние под `sync.Lock` — четыре слова состояния меняются вместе, без замка на
свободно-поточной сборке два потока порвали бы их пополам и выдали одинаковые числа.
"""
from kernel import system_acts
from sync.base import LEVEL_META
from sync.locks import Lock

_MASK = (1 << 64) - 1
#: Байт зерна: 32 = четыре 64-битных слова состояния целиком.
SEED_BYTES = 32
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
            # Одно обращение к внешней среде за жизнь генератора — тремя актами через дверь ядра.
            entropy = int.from_bytes(system_acts.random_bytes(SEED_BYTES), 'little')
            pid = system_acts.pid()
            ticks = int(system_acts.monotonic() * 1_000_000_000)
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


#: Процессный генератор: один на процесс, засеивается при первом обращении после старта ядра.
_process = None
_process_lock = Lock('kernel-random-seed', level=LEVEL_META, floor_check=False)


def process_random():
    """Генератор случайности процесса (идентификаторы, талоны карантина); до старта ядра — ошибка актов."""
    global _process
    generator = _process
    if generator is not None:
        return generator
    with _process_lock.held(_always_actual):
        if _process is None:
            _process = IdentifierRandom(name='process-random')     # зерно — актами, один раз за жизнь процесса
        return _process


def process_random_bytes(count):
    return process_random().next_bytes(count)
