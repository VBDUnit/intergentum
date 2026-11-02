# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Комплексные QMF-банки SBR: анализ 32 полосы, синтез 64 полосы (ISO/IEC 14496-3 §4.6.18.4)."""
import math
from .tables import (_sbr_qmf_prototype)
from ....core.common import (beast)


_sbr__TBL = None                      # строится при первом использовании, публикуется целиком

_sbr__SYN_OFF = (0, 192, 256, 448, 512, 704, 768, 960, 1024, 1216)


def _sbr__ensure_tables():
    """QMF-банки SBR строго по ISO/IEC 14496-3 §4.6.18.4 (формулы стандарта).
    Анализ (32 полосы, ядро): z(n)=x(n)*c(2n); u(n)=sum_j z(n+64j);
        X(k)=sum_n u(n)*2*exp(i*pi*(k+0.5)*(2n-0.5)/64).
    Синтез (64 полосы): v(n)=(1/64)*sum_k Re(X(k)*exp(i*pi*(k+0.5)*(2n-255)/128));
        out(i)=sum_j v(off_j+i)*c(64j+i).
    c -- 640-точечное окно стандарта. Цепочка анализ->синтез даёт почти идеальную реконструкцию
    с усилением ровно 1 (множитель 2 в анализе, 1/64 в синтезе): импульс даёт полуполосный sinc
    с пиком +1.0."""
    global _sbr__TBL
    tbl = _sbr__TBL
    if tbl is not None:
        return tbl
    us = _sbr_qmf_prototype()
    # ISO-таблица c: развёртка из половины по симметрии теряет знак в n=384 и n=512
    # (правые начала блоков с отрицательным знаком) -- восстанавливаем.
    c = list(us)
    c[384] = -c[384]
    c[512] = -c[512]
    ds = c[0::2]                      # окно анализа c(2n), 320 тапов (ISO)
    ana = []
    for k in range(32):
        row_c = []
        row_s = []
        for n in range(64):
            ang = math.pi * (k + 0.5) * (2 * n - 0.5) / 64.0
            row_c.append(2.0 * math.cos(ang))
            row_s.append(2.0 * math.sin(ang))
        ana.append((row_c, row_s))
    syn = []
    for n in range(128):
        row_c = []
        row_s = []
        for k in range(64):
            ang = math.pi * (k + 0.5) * (2 * n - 255) / 128.0
            row_c.append(math.cos(ang) / 64.0)
            row_s.append(math.sin(ang) / 64.0)
        syn.append((row_c, row_s))
    tbl = {'us': us, 'c': c, 'ds': ds, 'ana': ana, 'syn': syn, 'us_syn': c}
    _sbr__TBL = tbl                   # публикация одной ссылкой: таблица уже достроена
    return tbl


class _sbr_AnalysisQmf:
    """Комплексный анализ: 32 входных сэмпла ядра -> 32 комплексных поддиапазона/слот.

    Скользящий буфер x[320] хранится между вызовами."""
    __slots__ = ('x', 'tbl')

    def __init__(self):
        self.tbl = _sbr__ensure_tables()
        self.x = [0.0] * 320

    def slot(self, samples32, state=None):
        """Один слот: 32 входных сэмпла -> список из 32 комплексных X[k]."""
        h = beast(state)
        h.stress(1, 'qmf.ana')
        x = self.x
        tbl = self.tbl
        ds = tbl['ds']
        for n in range(319, 31, -1):
            x[n] = x[n - 32]
        for i in range(32):
            x[i] = samples32[31 - i]
        u = [0.0] * 64
        for n in range(64):
            s = x[n] * ds[n]
            s += x[n + 64] * ds[n + 64]
            s += x[n + 128] * ds[n + 128]
            s += x[n + 192] * ds[n + 192]
            s += x[n + 256] * ds[n + 256]
            u[n] = s
        out = []
        ana = tbl['ana']
        for k in range(32):
            ck, sk = ana[k]
            re = im = 0.0
            for n in range(64):
                un = u[n]
                re += un * ck[n]
                im += un * sk[n]
            out.append(complex(re, im))
        return out


class _sbr_SynthesisQmf:
    """Комплексный синтез: 64 комплексных поддиапазона -> 64 выходных сэмпла/слот.

    Скользящий буфер v[1280] хранится между вызовами."""
    __slots__ = ('v', 'tbl')

    def __init__(self):
        self.tbl = _sbr__ensure_tables()
        self.v = [0.0] * 1280

    def slot(self, x64, state=None):
        """Один слот: список из 64 комплексных X[k] -> 64 выходных сэмпла."""
        h = beast(state)
        h.stress(1, 'qmf.syn')
        v = self.v
        tbl = self.tbl
        for n in range(1279, 127, -1):
            v[n] = v[n - 128]
        syn = tbl['syn']
        for n in range(128):
            cn, sn = syn[n]
            s = 0.0
            for k in range(64):
                xk = x64[k]
                s += xk.real * cn[k] - xk.imag * sn[k]
            v[n] = s
        us = tbl['us_syn']   # окно синтеза (знаки в n=384, 512 -- как в таблице стандарта)
        off = _sbr__SYN_OFF
        out = [0.0] * 64
        for nn in range(64):
            acc = 0.0
            for j in range(10):
                # out[i] = sum_j v[off[j] + i] * c[64j + i] (ISO/IEC 14496-3 §4.6.18.4.2)
                acc += v[off[j] + nn] * us[64 * j + nn]
            out[nn] = acc
        return out
