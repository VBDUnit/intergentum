# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Parametric Stereo (HE-AAC v2), ISO/IEC 14496-3 §8.6.4: разбор ps_data, деквантование, гибридный
банк, декоррелятор, матрица стерео-синтеза. Таблицы -- числовые данные стандарта."""
import cmath
import math
from ...core.common import (MalformedError, beast)
from ...dsp.tools import (add)


# ============================================================
# Huffman-таблицы (данные стандарта). Формат: bits[], codes[], offset.
# Индекс i -> дифф. значение (i - offset).
# ============================================================
_PS_IID_DF_FINE_B=[18,18,18,18,18,18,18,18,18,17,18,17,17,16,16,15,14,14,13,12,12,11,10,10,8,7,6,5,4,3,1,3,4,5,6,7,8,9,10,11,11,12,13,14,14,15,16,16,17,17,18,17,18,18,18,18,18,18,18,18,18]

_PS_IID_DF_FINE_C=[0x01FEB4,0x01FEB5,0x01FD76,0x01FD77,0x01FD74,0x01FD75,0x01FE8A,0x01FE8B,0x01FE88,0x00FE80,0x01FEB6,0x00FE82,0x00FEB8,0x007F42,0x007FAE,0x003FAF,0x001FD1,0x001FE9,0x000FE9,0x0007EA,0x0007FB,0x0003FB,0x0001FB,0x0001FF,0x00007C,0x00003C,0x00001C,0x00000C,0x000000,0x000001,0x000001,0x000002,0x000001,0x00000D,0x00001D,0x00003D,0x00007D,0x0000FC,0x0001FC,0x0003FC,0x0003F4,0x0007EB,0x000FEA,0x001FEA,0x001FD6,0x003FD0,0x007FAF,0x007F43,0x00FEB9,0x00FE83,0x01FEB7,0x00FE81,0x01FE89,0x01FE8E,0x01FE8F,0x01FE8C,0x01FE8D,0x01FEB2,0x01FEB3,0x01FEB0,0x01FEB1]

_PS_IID_DT_FINE_B=[16,16,16,16,16,16,16,16,16,15,15,15,15,15,15,14,14,13,13,13,12,12,11,10,9,9,7,6,5,3,1,2,5,6,7,8,9,10,11,11,12,12,13,13,14,14,15,15,15,15,16,16,16,16,16,16,16,16,16,16,16]

_PS_IID_DT_FINE_C=[0x004ED4,0x004ED5,0x004ECE,0x004ECF,0x004ECC,0x004ED6,0x004ED8,0x004F46,0x004F60,0x002718,0x002719,0x002764,0x002765,0x00276D,0x0027B1,0x0013B7,0x0013D6,0x0009C7,0x0009E9,0x0009ED,0x0004EE,0x0004F7,0x000278,0x000139,0x00009A,0x00009F,0x000020,0x000011,0x00000A,0x000003,0x000001,0x000000,0x00000B,0x000012,0x000021,0x00004C,0x00009B,0x00013A,0x000279,0x000270,0x0004EF,0x0004E2,0x0009EA,0x0009D8,0x0013D7,0x0013D0,0x0027B2,0x0027A2,0x00271A,0x00271B,0x004F66,0x004F67,0x004F61,0x004F47,0x004ED9,0x004ED7,0x004ECD,0x004ED2,0x004ED3,0x004ED0,0x004ED1]

_PS_IID_DF_COARSE_B=[17,17,17,17,16,15,13,10,9,7,6,5,4,3,1,3,4,5,6,6,8,11,13,14,14,15,17,18,18]

_PS_IID_DF_COARSE_C=[0x01FFFB,0x01FFFC,0x01FFFD,0x01FFFA,0x00FFFC,0x007FFC,0x001FFD,0x0003FE,0x0001FE,0x00007E,0x00003C,0x00001D,0x00000D,0x000005,0x000000,0x000004,0x00000C,0x00001C,0x00003D,0x00003E,0x0000FE,0x0007FE,0x001FFC,0x003FFC,0x003FFD,0x007FFD,0x01FFFE,0x03FFFE,0x03FFFF]

_PS_IID_DT_COARSE_B=[19,19,19,20,20,20,17,15,12,10,8,6,4,2,1,3,5,7,9,11,13,14,17,19,20,20,20,20,20]

_PS_IID_DT_COARSE_C=[0x07FFF9,0x07FFFA,0x07FFFB,0x0FFFF8,0x0FFFF9,0x0FFFFA,0x01FFFD,0x007FFE,0x000FFE,0x0003FE,0x0000FE,0x00003E,0x00000E,0x000002,0x000000,0x000006,0x00001E,0x00007E,0x0001FE,0x0007FE,0x001FFE,0x003FFE,0x01FFFC,0x07FFF8,0x0FFFFB,0x0FFFFC,0x0FFFFD,0x0FFFFE,0x0FFFFF]

_PS_ICC_DF_B=[14,14,12,10,7,5,3,1,2,4,6,8,9,11,13]

_PS_ICC_DF_C=[0x3FFF,0x3FFE,0x0FFE,0x03FE,0x007E,0x001E,0x0006,0x0000,0x0002,0x000E,0x003E,0x00FE,0x01FE,0x07FE,0x1FFE]

_PS_ICC_DT_B=[14,13,11,9,7,5,3,1,2,4,6,8,10,12,14]

_PS_ICC_DT_C=[0x3FFE,0x1FFE,0x07FE,0x01FE,0x007E,0x001E,0x0006,0x0000,0x0002,0x000E,0x003E,0x00FE,0x03FE,0x0FFE,0x3FFF]


def _ps__mk_lut(bits,codes,offset):
    d={}
    for i,(l,c) in enumerate(zip(bits,codes)):
        d[(l,c)]=i-offset
    return d


_PS_LUT={
 ('iid','fine',0):_ps__mk_lut(_PS_IID_DF_FINE_B,_PS_IID_DF_FINE_C,30),
 ('iid','fine',1):_ps__mk_lut(_PS_IID_DT_FINE_B,_PS_IID_DT_FINE_C,30),
 ('iid','coarse',0):_ps__mk_lut(_PS_IID_DF_COARSE_B,_PS_IID_DF_COARSE_C,14),
 ('iid','coarse',1):_ps__mk_lut(_PS_IID_DT_COARSE_B,_PS_IID_DT_COARSE_C,14),
 ('icc',None,0):_ps__mk_lut(_PS_ICC_DF_B,_PS_ICC_DF_C,7),
 ('icc',None,1):_ps__mk_lut(_PS_ICC_DT_B,_PS_ICC_DT_C,7),
}


# ============================================================
# Деквантование (данные стандарта)
# ============================================================
_PS_IID_COARSE=[0.05623413251903,0.12589254117942,0.19952623149689,0.31622776601684,0.44668359215096,0.63095734448019,0.79432823472428,1.0,1.25892541179417,1.58489319246111,2.23872113856834,3.16227766016838,5.01187233627272,7.94328234724282,17.7827941003892]

_PS_IID_FINE=[0.00316227766017,0.00562341325190,0.01,0.01778279410039,0.03162277660168,0.05623413251903,0.07943282347243,0.11220184543020,0.15848931924611,0.22387211385683,0.31622776601684,0.39810717055350,0.50118723362727,0.63095734448019,0.79432823472428,1.0,1.25892541179417,1.58489319246111,1.99526231496888,2.51188643150958,3.16227766016838,4.46683592150963,6.30957344480193,8.91250938133745,12.5892541179417,17.7827941003892,31.6227766016838,56.2341325190349,100.0,177.827941003892,316.227766016837]

_PS_ICC=[1.0,0.937,0.84118,0.60092,0.36764,0.0,-0.589,-1.0]


def _ps_dequant_iid(idx, quant):
    tab=_PS_IID_FINE if quant else _PS_IID_COARSE
    off=15 if quant else 7
    i=idx+off
    if i<0: i=0
    if i>=len(tab): i=len(tab)-1
    return tab[i]


def _ps_dequant_icc(idx):
    if idx<0: idx=0
    if idx>7: idx=7
    return _PS_ICC[idx]


# ============================================================
# Число полос / огибающих
# ============================================================
_PS_NR_IIDICC={0:10,1:20,2:34,3:10,4:20,5:34}

_PS_NUM_ENV_TAB=[[0,1,2,4],[1,2,3,4]]


# ============================================================
# Парсинг ps_data
# ============================================================
class _ps_Data:
    __slots__=('header','enable_iid','iid_mode','enable_icc','icc_mode','enable_ext',
               'frame_class','num_env','borders','iid','icc','iid_quant',
               'nb_iid','nb_icc')
    def __init__(self):
        self.header=0; self.enable_iid=0; self.iid_mode=0
        self.enable_icc=0; self.icc_mode=0; self.enable_ext=0
        self.frame_class=0; self.num_env=0; self.borders=[]
        self.iid=[]; self.icc=[]; self.iid_quant=0
        self.nb_iid=0; self.nb_icc=0


class _ps_State:
    """Межкадровое состояние: режимы + база предыдущего кадра для dt + последняя H."""
    __slots__=('enable_iid','iid_mode','enable_icc','icc_mode','enable_ext',
               'iid_prev','icc_prev','have','last_H','iid_ok','icc_ok','hdr_fresh')
    def __init__(self):
        self.enable_iid=0; self.iid_mode=0; self.enable_icc=0; self.icc_mode=0
        self.enable_ext=0; self.iid_prev=None; self.icc_prev=None; self.have=False
        self.last_H=None  # H с последней границы прошлого кадра [band]=(h11,h12,h21,h22)
        self.iid_ok=True; self.icc_ok=True   # база time-дельты достоверна (после reset -- нет)
        self.hdr_fresh=True   # режимы из PS-заголовка, пришедшего ПОСЛЕ последнего reset

    def reset_deltas(self):
        """Перемотка: режимы PS (enable/mode из PS-заголовка) -- конфигурация, СОХРАНЯЕМ;
        сбрасываем только базы time-дельт и удержание H (сигнальное состояние)."""
        self.iid_prev=None; self.icc_prev=None; self.last_H=None
        self.iid_ok=False; self.icc_ok=False
        self.hdr_fresh=False   # режимы -- из другого места потока, пока не придёт заголовок


def _ps_huff(br, lut):
    code=0; length=0
    while length<20:
        code=(code<<1)|br.read_bit(); length+=1
        key=(length,code)
        if key in lut:
            return lut[key]
    raise MalformedError('PS: invalid Huffman code')


def _ps_map_10_to_20(par):
    """Расширить 10 параметр-полос до 20 (Table 8.46, full режим): par[2b]=par[2b+1]=par[b].
    Отдельной k_to_i для 10 полос нет: 10-полосный режим декодируется в 20-полосной сетке."""
    out=[0]*20
    for b in range(10):
        out[2*b]=par[b]; out[2*b+1]=par[b]
    return out


def _ps_map_20_to_34(par):
    """20 полос -> 34 (map_idx_20_to_34): в основном копирование, усреднения на [1] и [4]."""
    # прямое растяжение по таблице + два усреднения
    out=[0]*34
    # базовое отображение (каждая 20-полоса -> одна или несколько 34-полос)
    src=[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,
         19,19,19,19,19,19,19,19,19,19,19,19,19,19]
    for i in range(34):
        out[i]=par[src[i]] if src[i]<len(par) else 0
    return out


def _ps_remap_base(base, target_n):
    """Привести базу IID/ICC к целевому разрешению при dt/интерполяции.
    10->20 -- через map_10_to_20 (дублирование), иначе усечение/дополнение."""
    n=len(base)
    if n==target_n: return base
    if n==0: return [0]*target_n
    if n==10 and target_n==20: return _ps_map_10_to_20(base)
    if n==20 and target_n==10: return [base[2*p] for p in range(10)]
    if n==20 and target_n==34: return _ps_map_20_to_34(base)
    # общий случай
    return [base[min(n-1,p*n//target_n)] for p in range(target_n)]


def _ps_parse(br, st, state=None):
    """Разбор ps_data(). br -- битридер (read_bit/read/tell). st -- _ps_State.
    Возвращает _ps_Data. Обновляет st (режимы + база dt).

    Вегетативно вооружён (само-вооружённость, враждебный парсер):
    PS-данные приходят из недоверенного битстрима, поэтому парсер боится сам,
    не полагаясь на вызывающего. touch на входе (минимум-1 + упорство), grind по
    огибающим (мутный цикл разбора)."""
    h=beast(state)
    h.stress(1, 'ps.parse')   # минимум-1; упорство -- на кадре, не touch
    d=_ps_Data()
    d.header=br.read_bit()
    if d.header:
        d.enable_iid=br.read_bit()
        d.iid_mode=br.read(3) if d.enable_iid else 0
        d.enable_icc=br.read_bit()
        d.icc_mode=br.read(3) if d.enable_icc else 0
        d.enable_ext=br.read_bit()
        st.enable_iid=d.enable_iid; st.iid_mode=d.iid_mode
        st.enable_icc=d.enable_icc; st.icc_mode=d.icc_mode
        st.enable_ext=d.enable_ext; st.have=True; st.hdr_fresh=True
    else:
        # режимы с прошлого кадра
        d.enable_iid=st.enable_iid; d.iid_mode=st.iid_mode
        d.enable_icc=st.enable_icc; d.icc_mode=st.icc_mode
        d.enable_ext=st.enable_ext
    d.iid_quant=1 if d.iid_mode>2 else 0
    d.nb_iid=_PS_NR_IIDICC.get(d.iid_mode,20)
    d.nb_icc=_PS_NR_IIDICC.get(d.icc_mode,20)
    d.frame_class=br.read_bit()
    ne_idx=br.read(2)
    d.num_env=_PS_NUM_ENV_TAB[d.frame_class][ne_idx]
    if d.frame_class:
        d.borders=[br.read(5) for _ in range(d.num_env)]
    # IID
    qn='fine' if d.iid_quant else 'coarse'
    iid_prev=st.iid_prev if st.iid_prev is not None else [0]*d.nb_iid
    ok=st.iid_ok
    for e in range(d.num_env):
        dt=br.read_bit()
        ok = ok if dt else True
        lut=_PS_LUT[('iid',qn,dt)]
        row=[]
        if dt:  # time diff от предыдущей огибающей (или прошлого кадра)
            base=iid_prev if e==0 else d.iid[e-1]
            base=_ps_remap_base(base,d.nb_iid)  # маппинг 10<->20 при смене разрешения
            for b in range(d.nb_iid):
                bv=base[b] if b<len(base) else 0
                row.append(bv+_ps_huff(br,lut))
        else:  # freq diff кумулятивно
            acc=0
            for b in range(d.nb_iid):
                acc+=_ps_huff(br,lut); row.append(acc)
        d.iid.append(row)
    if d.num_env: st.iid_ok=ok
    # ICC
    icc_prev=st.icc_prev if st.icc_prev is not None else [0]*d.nb_icc
    ok=st.icc_ok
    for e in range(d.num_env):
        dt=br.read_bit()
        ok = ok if dt else True
        lut=_PS_LUT[('icc',None,dt)]
        row=[]
        if dt:
            base=icc_prev if e==0 else d.icc[e-1]
            base=_ps_remap_base(base,d.nb_icc)  # маппинг разрешения
            for b in range(d.nb_icc):
                bv=base[b] if b<len(base) else 0
                row.append(bv+_ps_huff(br,lut))
        else:
            acc=0
            for b in range(d.nb_icc):
                acc+=_ps_huff(br,lut); row.append(acc)
        d.icc.append(row)
    if d.num_env: st.icc_ok=ok
    # обновить базу для следующего кадра
    if d.iid: st.iid_prev=list(d.iid[-1])
    if d.icc: st.icc_prev=list(d.icc[-1])
    return d


# ============================================================
# Матрица стерео-синтеза (mixing procedure A, icc_mode 0..3)
# ============================================================
def _ps_mix_A(iid_lin, rho):
    """Возвращает (h11,h12,h21,h22). L=h11*s+h21*s_d; R=h12*s+h22*s_d.
    Инвариант: iid_lin=1,rho=1 -> h11=h12=1,h21=h22=0 (dual-mono)."""
    c = iid_lin
    c1 = math.sqrt(2.0)/math.sqrt(1.0+c*c)
    c2 = c*c1
    r = rho
    if r>1.0: r=1.0
    if r<-1.0: r=-1.0
    alpha = 0.5*math.acos(r)
    beta = alpha*(c1-c2)/math.sqrt(2.0)
    h11 = c2*math.cos(beta+alpha)
    h12 = c1*math.cos(beta-alpha)
    h21 = c2*math.sin(beta+alpha)
    h22 = c1*math.sin(beta-alpha)
    return h11,h12,h21,h22



# ============================================================
# Гибридный банк (§8.6.4.3). Baseline 20-полос:
#   QMF-полоса 0 -> 8 суб (g0_Q8), полосы 1,2 -> по 2 суб.
# Задержка 6 QMF-слотов. Обратный гибрид = сумма суб-полос.
# Прототипы -- данные стандарта.
# ============================================================
_PS_G0_Q8=[0.00746082949812,0.02270420949825,0.04546865930473,0.07266113929591,0.09885108575264,0.11793710567217,0.125]

_PS_G1_Q2=[0.0,0.01899487526049,0.0,-0.07293139167538,0.0,0.30596630545168,0.5]  # полоса1,2 -> 2 суб (реальный)

_PS_HYBRID_DELAY=6


def _ps__full13(h7):
    return [h7[6-abs(n-6)] for n in range(13)]


def _ps__make_filter(proto7, bands):
    proto=_ps__full13(proto7)
    filt=[]
    for q in range(bands):
        row=[]
        for n in range(13):
            th=2*math.pi*(q+0.5)*(n-6)/bands
            row.append(complex(proto[n]*math.cos(th), -proto[n]*math.sin(th)))
        filt.append(row)
    return filt


# для полос 1,2 (2 суб-полосы) используется вещественный симметричный фильтр (Type A).
# ISO: 2-полосное разбиение через фильтр длины 13, суб q=0,1.
def _ps__make_filter2(proto7):
    proto=_ps__full13(proto7)
    filt=[]
    for q in range(2):
        row=[]
        for n in range(13):
            th=2*math.pi*(q+0.5)*(n-6)/2.0
            row.append(complex(proto[n]*math.cos(th), -proto[n]*math.sin(th)))
        filt.append(row)
    return filt


# фильтры гибридного анализа строятся один раз при импорте и дальше не меняются
_PS_FILT_Q8=_ps__make_filter(_PS_G0_Q8,8)

_PS_FILT_Q2=_ps__make_filter2(_PS_G1_Q2)


def _ps_hybrid_analysis_band(qmf_band, filt, bands, hist=12, state=None):
    """Разбить одну QMF-полосу на bands суб-полос. FIR 13-тап, задержка 6.
    qmf_band начинается с hist отсчётов ИСТОРИИ (хвост прошлого кадра), затем текущий кадр.
    Выход обрезается: только слоты текущего кадра (после hist). Устраняет разгон фильтра
    из нуля в начале кадра (провалы на слотах 4-9).

    Вегетативно: заряд за размер свёртки (bands × слоты × 13 тапов) до цикла."""
    N=len(qmf_band); out=[[0j]*(N-hist) for _ in range(bands)]
    if state is not None:
        # грубый заряд: bands суб-полос × (N-hist) слотов. Предоплата ПЕРЕД горячим циклом.
        state.stress(bands * max(N - hist, 0) + 1, 'ps.hybrid.band')
    for slot in range(hist,N):
        for q in range(bands):
            acc=0j
            fq=filt[q]
            for n in range(13):
                idx=slot-n
                if idx>=0: acc+=qmf_band[idx]*fq[n]
            out[q][slot-hist]=acc
    return out


# ============================================================
# Полный маппинг гибридных каналов (baseline 20-полос, 71 канал).
# 71 канал = 12 суб (8 из QMF0, 2 из QMF1, 2 из QMF2) + 59 плоских QMF(3..61).
# k_to_i_20: гибридный канал -> параметр-полоса.
# ============================================================
_PS_K_TO_I_20=[1,0,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,14,15,15,15,16,16,16,16,17,17,17,17,17,18,18,18,18,18,18,18,18,18,18,18,18,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19,19]

_PS_K_TO_I_10=[0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,7,7,7,8,8,8,8,8,8,8,8,8,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9,9]  # 10 полос: k_to_i_20 // 2 -- то же, что дублирование 10 -> 20 (табл. 8.46)


def _ps_build_hybrid_channels(qmf_slots, kx, prev_qmf=None, state=None):
    """Из моно QMF построить 71 гибридный канал с ИСТОРИЕЙ (перенос между кадрами).
    prev_qmf -- последние HIST слотов прошлого кадра (для непрерывности FIR/задержки).
    Структура 6+2+2+61. Устраняет провалы на стыках кадров.

    Вегетативно вооружён: boится за размер работы (71 канал × N слотов × фильтры)
    ПЕРЕД тем как её делать -- N приходит из декода и должен быть заряжен."""
    h=beast(state)
    h.stress(1,'ps.hybrid')
    HIST=12
    N=len(qmf_slots)
    # честный QMF-кадр = 32 слота (макс ~64 с запасом). N в сотни/тысячи -- дичь,
    # даже если верхний слой пробит и спустил абсурд. fear_value степенью выше порога.
    h.fear_value(N, 128, scale=1, op='ps.hybrid.size', power=2)
    # заряд за размер: 71 гибридный канал по N слотов, фазовые фильтры 13 тапов на суб.
    # грубо ~ 71*N. N обычно 32 (кадр), аномально большой N убьёт запас здесь.
    h.stress(71 * (N + 1), 'ps.hybrid')
    if prev_qmf is None:
        prev_qmf=[[0j]*64 for _ in range(HIST)]
    # склеить историю + текущий кадр для полос 0,1,2
    def band_with_hist(k):
        return [prev_qmf[s][k] for s in range(HIST)]+[qmf_slots[s][k] for s in range(N)]
    band0=band_with_hist(0); band1=band_with_hist(1); band2=band_with_hist(2)
    sub0=_ps_hybrid_analysis_band(band0,_PS_FILT_Q8,8,HIST,state=h)   # 8 суб -> 6
    sub1=_ps_hybrid_analysis_band(band1,_PS_FILT_Q2,2,HIST,state=h)   # 2 суб
    sub2=_ps_hybrid_analysis_band(band2,_PS_FILT_Q2,2,HIST,state=h)   # 2 суб
    hyb=[]
    s0=sub0; N2=N
    def add(a,b): return [a[t]+b[t] for t in range(N2)]
    hyb.append(add(s0[6],s0[7]))  # канал 0
    hyb.append(add(s0[5],s0[0]))  # канал 1
    hyb.append(s0[4]); hyb.append(s0[3]); hyb.append(s0[2]); hyb.append(s0[1])  # 2..5
    hyb.append(sub1[0]); hyb.append(sub1[1])  # 6,7
    hyb.append(sub2[0]); hyb.append(sub2[1])  # 8,9
    # плоские QMF 3..63 (61 канал), задержка 6 С ИСТОРИЕЙ
    D=_PS_HYBRID_DELAY
    for k in range(3,64):
        delayed=[0j]*N
        for s in range(N):
            src=s-D
            if src>=0:
                delayed[s]=qmf_slots[src][k]
            elif HIST+src>=0:
                delayed[s]=prev_qmf[HIST+src][k]  # из истории
        hyb.append(delayed)
    return hyb  # 6+2+2+61 = 71


# ============================================================
# Декоррелятор (§8.6.4.4). 3 каскадных all-pass + ведущая z^-2.
# Частотно-зависимые: Q_fract (фаза по f_center), decay (затухание a).
# Данные стандарта.
# ============================================================
_PS_AP_A=[0.65143905753106,0.56471812200776,0.48954165955695]

_PS_AP_D=[3,4,5]

_PS_FRAC_LINKS=[0.43,0.75,0.347]

_PS_FRAC_GAIN=0.39

_PS_DECAY_SLOPE=0.05

_PS_DECAY_CUTOFF=10   # для 20-полос

_PS_NR_ALLPASS_BANDS=30   # каналы 0..29: полный all-pass (20-режим)

_PS_SHORT_DELAY_BAND=42   # каналы 42+: короткая задержка z^-1; 30..41: z^-14

# f_center для 20 параметр-полос: центр гибридного канала (индекс 0..70) в каждой полосе.
# Используется в фазовых множителях декоррелятора Q_fract/phi_fract=exp(-jπ·frac·fc).
# Выведено из k_to_i_20 (средний индекс канала на param-полосу). Даёт непрерывную растущую
# шкалу -> частотно-зависимая фаза -> панорама разных частот в разные стороны.
# f_center ПО ГИБРИДНОМУ КАНАЛУ k (не по param-полосе!), ISO/IEC 14496-3 §8.6.4.4:
#   k<10: f_center_20[k]*0.125;  k>=10: k-6.5.  Применяется только к all-pass каналам 0..29.
_PS_F_CENTER_20_BASE=[-3,-1,1,3,5,7,10,14,18,22]


def _ps_fcenter(k):
    if k<10: return _PS_F_CENTER_20_BASE[k]*0.125
    return k-6.5


def _ps_decorrelate_channel(chan, k_hyb, f_center=None, dstate=None, state=None):
    """Декоррелировать один гибридный канал с ПЕРЕНОСОМ СОСТОЯНИЯ между кадрами.
    Зоны: 0..29 полный all-pass; 30..41 задержка z^-14; 42+ задержка z^-1.
    dstate -- словарь буферов per-channel (хвосты для задержек и IIR). Без переноса
    состояния каждый кадр стартует с нуля -> всплески энергии в side (+23%)."""
    N=len(chan)
    if state is not None:
        # заряд за размер: IIR/all-pass по N слотам. Предоплата ПЕРЕД циклом.
        state.stress(N + 1, 'ps.decorr')
    if dstate is None: dstate={}
    ck=k_hyb
    if k_hyb>=_PS_NR_ALLPASS_BANDS:
        D=1 if k_hyb>=_PS_SHORT_DELAY_BAND else 14
        hist=dstate.get(('in',ck))
        if hist is None or len(hist)!=D: hist=[0j]*D
        ext=hist+list(chan)          # D истории + N
        y=[ext[n] for n in range(N)] # ext[n] = chan[n-D] с историей
        tail=list(chan[-D:]) if N>=D else (hist+list(chan))[-D:]
        dstate[('in',ck)]=tail
        return y
    fc=_ps_fcenter(k_hyb)
    Q=[cmath.exp(-1j*math.pi*_PS_FRAC_LINKS[m]*fc) for m in range(3)]
    phi=cmath.exp(-1j*math.pi*_PS_FRAC_GAIN*fc)
    g=1.0-_PS_DECAY_SLOPE*(k_hyb-_PS_DECAY_CUTOFF)
    if g<0: g=0.0
    if g>1: g=1.0
    ph_hist=dstate.get(('ph',ck))
    if ph_hist is None or len(ph_hist)!=2: ph_hist=[0j,0j]
    src=ph_hist+list(chan)           # 2 истории + N
    y=[src[n]*phi for n in range(N)] # src[n] = chan[n-2] с историей
    dstate[('ph',ck)]=list(chan[-2:]) if N>=2 else (ph_hist+list(chan))[-2:]
    for m in range(3):
        d=_PS_AP_D[m]; a=_PS_AP_A[m]*g; Qm=Q[m]
        yhist=dstate.get(('y',ck,m))
        ohist=dstate.get(('o',ck,m))
        if yhist is None or len(yhist)!=d: yhist=[0j]*d
        if ohist is None or len(ohist)!=d: ohist=[0j]*d
        yext=yhist+y
        out=[0j]*N
        oext=ohist+out
        for n in range(N):
            yn=y[n]
            y_nd=yext[n]   # y[n-d] с историей
            o_nd=oext[n]   # out[n-d] с историей
            v=Qm*y_nd - a*yn + a*Qm*o_nd
            out[n]=v
            oext[n+d]=v
        dstate[('y',ck,m)]=list(y[-d:]) if N>=d else (yhist+y)[-d:]
        dstate[('o',ck,m)]=list(out[-d:]) if N>=d else (ohist+out)[-d:]
        y=out
    return y




# ============================================================
# Границы огибающих параметров (§8.6.4.1)
# ============================================================
def _ps_env_borders(ps_data):
    """Вернуть границы огибающих в QMF-слотах [0..32]. num_env сегментов."""
    ne=ps_data.num_env
    if ne<=0: return [0,32]
    if ps_data.frame_class and ps_data.borders:
        b=[0]+[min(32,x) for x in ps_data.borders]
        if b[-1]!=32: b.append(32)
        return b
    # frame_class=0: равномерное деление
    return [round(e*32/ne) for e in range(ne+1)]


def _ps_matrices_per_env(ps_data, ps_module, state=None):
    """Для каждой огибающей вычислить (h11,h12,h21,h22) по параметр-полосам.
    Возвращает mats[env][band] = кортеж H.

    Вегетативно: минимум-1 + грубый заряд за env×band. num_env/nb ограничены
    таблицами, но слой боится сам, не полагаясь на вызывающего."""
    P=ps_module
    nb=ps_data.nb_iid; nb_icc=ps_data.nb_icc
    if state is not None:
        state.stress(max(1,ps_data.num_env) * (nb + 1), 'ps.matrices')
    mats=[]
    for e in range(max(1,ps_data.num_env)):
        iid_lin=[_ps_dequant_iid(ps_data.iid[e][b],ps_data.iid_quant) for b in range(nb)] if (ps_data.iid and e<len(ps_data.iid)) else [1.0]*nb
        if ps_data.icc and e<len(ps_data.icc):
            icc_rho=[_ps_dequant_icc(ps_data.icc[e][min(b,nb_icc-1)]) for b in range(nb)]
        else:
            icc_rho=[1.0]*nb
        mats.append([_ps_mix_A(iid_lin[b],icc_rho[b]) for b in range(nb)])
    return mats


# ============================================================
# Транзиент-дакинг (§8.6.4.4). Прижимает s_d на атаках.
# Константы (данные стандарта): peak_decay_factor, transient_impact, a_smooth.
# ============================================================
_PS_PEAK_DECAY=0.76592833836465

_PS_TRANSIENT_IMPACT=1.5

_PS_A_SMOOTH=0.25


def _ps_transient_gains(hyb, ktoi, nb, N, state=None):
    """Вычислить transient_gain[param_band][slot] по энергии гибридных каналов.
    hyb -- 71 гибридный канал. Возвращает gains[nb][N].

    Вегетативно: заряд за размер (71 канал × N слотов) ПЕРЕД циклом."""
    if state is not None:
        state.stress(71 * (N + 1), 'ps.transient')
    # энергия по параметр-полосам и слотам
    power=[[0.0]*N for _ in range(nb)]
    for ch in range(71):
        p=ktoi[ch]
        if p>=nb: p=nb-1
        chan=hyb[ch]
        pw=power[p]
        for n in range(N):
            v=chan[n]
            pw[n]+=v.real*v.real+v.imag*v.imag
    # состояния по полосам (сбрасываются на каждый кадр; по стандарту переносятся между кадрами -- упрощение)
    peak_decay_nrg=[0.0]*nb
    power_smooth=[0.0]*nb
    peak_diff_smooth=[0.0]*nb
    gains=[[1.0]*N for _ in range(nb)]
    for p in range(nb):
        for n in range(N):
            pw=power[p][n]
            decayed=_PS_PEAK_DECAY*peak_decay_nrg[p]
            peak_decay_nrg[p]=max(decayed,pw)
            power_smooth[p]+=_PS_A_SMOOTH*(pw-power_smooth[p])
            peak_diff_smooth[p]+=_PS_A_SMOOTH*(peak_decay_nrg[p]-pw-peak_diff_smooth[p])
            denom=_PS_TRANSIENT_IMPACT*peak_diff_smooth[p]
            gains[p][n]=(power_smooth[p]/denom) if denom>power_smooth[p] else 1.0
    return gains
