# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Вегетативное ядро: Budget / Limits / ChargedBuffer.

Вкопировано из microcrypto.py заказчика (его код/лицензия), гомеостаз сохранён,
исключения подключены к нашей иерархии (SerotoninExhausted / CortisolExceeded).
Перекалибровка — под диск, профиль «документы» и НИЖНЮЮ границу слабого железа
(§5.5/§22 канона): защита ЭМЕРДЖЕНТНА из цен, а не из явных «if размер > X».

Три оси:
  - серотонин (_ticks): плоская база × множитель; stress(n) списывает вес операции
    (пол не ниже n и не ниже 1) + упорство за гейтом (лавина от номера операции);
  - вложенность (descend/ascend): выше nest_floor штраф растёт как (num/den)^depth —
    кольца/самоссылки/бездны выжигают серотонин задолго до питоновской стены стека;
  - кортизол (_live/_ceil): charge(n) резервирует живые байты ДО аллокации; бомба
    заявленного/распаковываемого объёма ловится здесь.

Стены-убийцы процесса ВЫКЛючены: истощение поднимает исключение, процесс не убиваем
(мы внутри процесса агента).
"""

from dataclasses import dataclass

from .errors import SerotoninExhausted, CortisolExceeded


@dataclass
class Limits:
    # --- кортизол: максимум пиковой одновременно живой памяти, байт ---
    max_memory: int = 512 * 1024 * 1024

    # --- серотонин: стартовый бюджет работы (ПЛОСКАЯ база, не от размера входа) ---
    # Честный элемент (директорная запись / шаг цепочки) ~ единицы тиков; честный
    # большой диск (миллионы элементов) проходит из дешевизны операции. Большой
    # честный -> публичный множитель. Плоский флуд дохнет на полу-в-1.
    serotonin_base: int = 256_000_000
    serotonin_mult: float = 1.0

    # упорство: до гейта ноль (горячий путь дёшев), за гейтом лавина (N^pow / gate^pow).
    persist_gate: int = 100_000_000
    persist_pow: int = 4

    # штраф вложенности: ниже nest_floor не растёт (честная глубина 5-50 — даром),
    # выше растёт как (num/den)^(depth-floor). Кольцо/бездна гибнут ~к 180 уровню,
    # задолго до питоновской стены стека (~1000).
    nest_floor: int = 24
    nest_num: int = 111
    nest_den: int = 100

    # относительный потолок кортизола: после зажатия метаданных сузить до
    # expected × margin (потоковая инфляция не превысит заявленное × margin).
    relative_margin: float = 1.5


DEFAULT = Limits()

_PEN_SCALE = 1000
_PEN_CAP = 10 ** 15


class Budget:
    """Единый объект бюджета, тащится насквозь. Без потоков, без глобалок."""

    __slots__ = ("_ticks", "_abs_mem", "_ceil", "_live", "_peak",
                 "_num", "_den", "_pstack", "_nfloor",
                 "_opcount", "_pgate", "_ppow", "_pden")

    def __init__(self, limits=DEFAULT, serotonin_mult=None):
        mult = limits.serotonin_mult if serotonin_mult is None else serotonin_mult
        mult = float(mult)
        if mult < 0.0:
            mult = 0.0
        self._ticks = int(int(limits.serotonin_base) * mult)
        self._abs_mem = int(limits.max_memory)
        self._ceil = int(limits.max_memory)
        self._live = 0
        self._peak = 0
        self._num = int(limits.nest_num)
        self._den = int(limits.nest_den)
        self._nfloor = int(limits.nest_floor)
        self._pstack = [_PEN_SCALE]
        self._opcount = 0
        self._pgate = int(limits.persist_gate)
        self._ppow = int(limits.persist_pow)
        self._pden = self._pgate ** self._ppow

    # -------------------- серотонин --------------------
    def stress(self, n):
        """Списать стресс ДО операции (правило 3: списал-чек-списал-чек)."""
        self._opcount += 1
        pen = self._pstack[-1]
        cost = (n * pen) // _PEN_SCALE
        if cost < n:
            cost = n
        if cost < 1:
            cost = 1
        self._ticks -= cost
        if self._ticks < 0:
            raise SerotoninExhausted("serotonin exhausted: work/suspicion budget spent")
        nop = self._opcount
        if nop > self._pgate:
            extra = (nop ** self._ppow) // self._pden
            if extra:
                self._ticks -= extra
                if self._ticks < 0:
                    raise SerotoninExhausted("serotonin exhausted: persistence (operation flood)")

    def stress_field(self, raw_len):
        """Зарядить серотонин ПО ДЛИНЕ поля ДО разбора его значения."""
        self.stress(raw_len)

    # -------------------- вложенность --------------------
    def descend(self):
        """Войти глубже: дороже, но только выше nest_floor (умеренная глубина — даром)."""
        self.stress(2)
        depth = len(self._pstack) - 1
        if depth >= self._nfloor:
            nxt = (self._pstack[-1] * self._num) // self._den
            if nxt > _PEN_CAP:
                nxt = _PEN_CAP
            if nxt < self._pstack[-1]:
                nxt = self._pstack[-1]
            self._pstack.append(nxt)
        else:
            self._pstack.append(self._pstack[-1])

    def ascend(self):
        if len(self._pstack) > 1:
            self._pstack.pop()

    # -------------------- кортизол --------------------
    def charge(self, n):
        """Зарезервировать n живых байт ДО выделения. Превышение -> CortisolExceeded."""
        if n < 0:
            raise ValueError("negative allocation size")
        new_live = self._live + n
        if new_live > self._ceil:
            raise CortisolExceeded(
                "cortisol exceeded: live memory (%d > %d)" % (new_live, self._ceil))
        self._live = new_live
        if new_live > self._peak:
            self._peak = new_live

    def release(self, n):
        self._live -= n
        if self._live < 0:
            self._live = 0

    def tighten_to_relative(self, expected_bytes, margin=None):
        """Сузить потолок кортизола до expected × margin (только ужесточает)."""
        if expected_bytes < 0:
            raise ValueError("negative expected size")
        if margin is None:
            margin = DEFAULT.relative_margin
        rel = int(expected_bytes * margin)
        new_ceiling = min(self._abs_mem, rel)
        if new_ceiling < self._live:
            new_ceiling = self._live
        self._ceil = new_ceiling

    # -------------------- отчётность --------------------
    @property
    def memory_peak(self):
        return self._peak

    @property
    def memory_live(self):
        return self._live

    @property
    def ticks_left(self):
        return self._ticks

    @property
    def depth(self):
        return len(self._pstack) - 1


class ChargedBuffer:
    """Растущий байтовый буфер под кортизолом — единственный санкционированный способ
    растить большой буфер. extend() заряжает кортизол ПЕРЕД ростом."""

    __slots__ = ("_b", "_buf", "_charged")

    def __init__(self, budget):
        self._b = budget
        self._buf = bytearray()
        self._charged = 0

    def extend(self, chunk):
        n = len(chunk)
        self._b.charge(n)
        self._charged += n
        self._buf.extend(chunk)

    def __len__(self):
        return len(self._buf)

    def take(self):
        """Вернуть содержимое как bytes и освободить внутренний буфер из кортизола."""
        result = bytes(self._buf)
        self._b.release(self._charged)
        self._charged = 0
        self._buf = bytearray()
        return result


def disk_limits(max_memory=None, serotonin_mult=1.0) -> Limits:
    """Фабрика лимитов под диск. max_memory=None -> дефолт (512 МБ абсолютный
    потолок кортизола); дампы сузят его до заявленного размера × margin."""
    lim = Limits()
    if max_memory is not None:
        lim.max_memory = int(max_memory)
    lim.serotonin_mult = float(serotonin_mult)
    return lim


def live_limits(volume_bytes, serotonin_mult=1.0) -> Limits:
    """Лимиты для ЖИВОГО пути ФС (§20/§26 само-вооружённость).

    Потолок кортизола = ёмкость диска + запас: честное чтение файла (буфер ≤ размер
    диска) проходит, а рост СВЕРХ ёмкости диска (возможен только при пробое
    структурного инварианта follow_chain) упирается в стену — последний рубеж §21.2.
    Серотонин — плоская база (§13/§23): диск имеет ≤ единиц млн кластеров, что много
    меньше базы, поэтому честный обход не жжёт; патология ловится битностью и
    инвариантом. Множитель (§27) поднимает оба гормона."""
    ceil = max(512 * 1024 * 1024, int(volume_bytes) + 64 * 1024 * 1024)
    lim = Limits(max_memory=ceil)
    lim.serotonin_mult = float(serotonin_mult)
    return lim
