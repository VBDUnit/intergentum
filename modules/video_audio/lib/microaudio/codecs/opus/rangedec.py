# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Range-декодер Opus по RFC 6716 §4.1 и §1.1.10 (ilog). Все операции -- бит-точная целочисленная
арифметика, как требует §4.1.
"""
from ...core.common import (MalformedError)


def _opus_ilog(x):
    """RFC 6716 §1.1.10: число бит для записи x (0 для x <= 0)."""
    return x.bit_length() if x > 0 else 0


class _opus_RangeDecoder:
    """Состояние декодера (RFC 6716 §4.1): пара (val, rng) 32-битных беззнаковых, запасной бит
    последнего прочитанного байта, счётчик «всего бит» (для оценки использованных бит, §4.1.6),
    и отдельное чтение сырых бит с конца кадра (§4.1.4)."""
    __slots__ = ('data', 'size', 'front', 'back', 'tail_acc', 'tail_len', 'rng', 'val', 'spare',
                 'bits_total', 'corrupt')

    def __init__(self, data):
        self.data = data
        self.size = len(data)
        self.front = 0                 # следующий байт для range-данных (с начала кадра)
        self.back = self.size - 1      # следующий байт для сырых бит (с конца кадра)
        self.tail_acc = 0              # накопленные сырые биты (младшие -- следующие к выдаче)
        self.tail_len = 0
        self.corrupt = False           # §4.1.5: равномерное целое вышло за диапазон
        # §4.1.1: инициализация по первому байту (или нулю, если байт нет)
        b0 = self._next_front_byte()
        self.rng = 128
        self.val = 127 - (b0 >> 1)
        self.spare = b0 & 1
        self.bits_total = 9            # §4.1.6: 9 до завершения первой нормализации (33 после)
        self._renormalize()

    def _next_front_byte(self):
        # §4.1.2.1: за концом кадра -- нули (даже если дальше в пакете есть другие данные)
        if self.front < self.size:
            b = self.data[self.front]
            self.front += 1
            return b
        return 0

    def _renormalize(self):
        # §4.1.2.1: пока rng <= 2**23 -- сдвиг на байт
        while self.rng <= 0x800000:
            self.bits_total += 8
            self.rng <<= 8
            b = self._next_front_byte()
            sym = (self.spare << 7) | (b >> 1)
            self.spare = b & 1
            self.val = ((self.val << 8) + (255 - sym)) & 0x7FFFFFFF

    # --- §4.1.2: два шага декодирования символа
    def target(self, ft):
        """Шаг 1: значение fs в [0, ft), лежащее внутри интервала декодируемого символа."""
        scale = self.rng // ft
        q = self.val // scale + 1
        return ft - (q if q < ft else ft)

    def commit(self, fl, fh, ft):
        """Шаг 2: обновление состояния тройкой (fl, fh, ft) выбранного символа + нормализация."""
        scale = self.rng // ft
        self.val -= scale * (ft - fh)
        if fl > 0:
            self.rng = scale * (fh - fl)
        else:
            self.rng -= scale * (ft - fh)
        self._renormalize()

    def symbol(self, freqs):
        """Символ по PDF в записи RFC (частоты f[0..n-1], ft = их сумма). Возвращает индекс k."""
        ft = sum(freqs)
        fs = self.target(ft)
        lo = 0
        for k, f in enumerate(freqs):
            hi = lo + f
            if fs < hi:
                self.commit(lo, hi, ft)
                return k
            lo = hi
        raise MalformedError('Opus: range decoder symbol search failed')   # недостижимо при ft = sum

    def symbol_icdf(self, icdf, ftb):
        """§4.1.3.3: символ по обратной CDF (icdf[k] = 2**ftb - fh[k], последний элемент 0)."""
        ft = 1 << ftb
        fs = self.target(ft)
        prev = ft
        for k, v in enumerate(icdf):
            hi = ft - v
            if fs < hi:
                self.commit(ft - prev if k else 0, hi, ft)
                return k
            prev = v
        raise MalformedError('Opus: icdf table not terminated')

    def flag(self, logp):
        """§4.1.3.2: бинарный символ, вероятность «1» = 2**-logp."""
        ft = 1 << logp
        if self.target(ft) < ft - 1:
            self.commit(0, ft - 1, ft)
            return 0
        self.commit(ft - 1, ft, ft)
        return 1

    def raw(self, nbits):
        """§4.1.4: nbits сырых бит с конца кадра, младшие первыми (может перекрываться с range-данными)."""
        if nbits <= 0:
            return 0
        while self.tail_len < nbits:
            if self.back >= 0:
                b = self.data[self.back]
                self.back -= 1
            else:
                b = 0                              # за началом кадра -- нули
            self.tail_acc |= b << self.tail_len
            self.tail_len += 8
        v = self.tail_acc & ((1 << nbits) - 1)
        self.tail_acc >>= nbits
        self.tail_len -= nbits
        self.bits_total += nbits
        return v

    def uniform(self, ft):
        """§4.1.5: равномерное целое в [0, ft). Старшие до 8 бит -- range-символом, остальные -- сырыми.
        Выход за диапазон -> кадр повреждён: насыщение до ft-1 и флаг corrupt."""
        if ft <= 1:
            return 0
        ftb = _opus_ilog(ft - 1)
        if ftb <= 8:
            t = self.target(ft)
            self.commit(t, t + 1, ft)
            return t
        extra = ftb - 8
        top = ((ft - 1) >> extra) + 1
        t = self.target(top)
        self.commit(t, t + 1, top)
        t = (t << extra) | self.raw(extra)
        if t >= ft:
            self.corrupt = True
            t = ft - 1
        return t

    # --- §4.1.6: оценка использованных бит
    def tell(self):
        """§4.1.6.1: целые биты (сверху)."""
        return self.bits_total - _opus_ilog(self.rng)

    def tell_eighths(self):
        """§4.1.6.2: в 1/8 бита (сверху). Три шага уточнения lg по квадрату Q15-мантиссы rng."""
        lg = _opus_ilog(self.rng)
        r = self.rng >> (lg - 16)
        for _ in range(3):
            r = (r * r) >> 15
            top = r >> 16
            lg = 2 * lg + top
            if top:
                r >>= 1
        return self.bits_total * 8 - lg

    def shrink(self, new_size):
        """RFC 6716 §4.5.1.3: уменьшить буфер на размер redundancy. Сырые биты дальше читаются с конца
        укороченного буфера; range-данные за его концом -- нули."""
        self.size = new_size
        self.back = new_size - 1
        self.tail_acc = 0
        self.tail_len = 0

    @property
    def final_range(self):
        """RFC 6716 §5.1: rng после декодирования -- то, что должно совпасть с энкодером (final range)."""
        return self.rng
