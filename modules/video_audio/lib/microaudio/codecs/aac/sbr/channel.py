# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SBR одного канала (и PS-синтез стерео): QMF-анализ ядра, генерация и подстройка ВЧ, QMF-синтез."""
from ..ps import (_PS_K_TO_I_10, _PS_K_TO_I_20, _ps_build_hybrid_channels, _ps_decorrelate_channel, _ps_env_borders, _ps_matrices_per_env, _ps_transient_gains)
from .hf import (_sbr_build_time_grid, _sbr_dequant_env_sce, _sbr_dequant_noise_sce, _sbr_env_estimate, _sbr_hf_assemble, _sbr_hf_calc_npatches, _sbr_hf_chirp, _sbr_hf_generate, _sbr_hf_inverse_filter, _sbr_make_f_noise, _sbr_make_f_tablelim, _sbr_sbr_gain_calc, _sbr_sbr_mapping)
from .qmf import (_sbr_AnalysisQmf, _sbr_SynthesisQmf)
from ....core.common import (beast)
from ....dsp.tools import (gain)

NUM_QMF_SLOTS = 32

NUM_TIME_SLOTS = 16

T_HFGEN = 8

ENV_ADJ_OFFSET = 2

# ДОМЕН (ISO/IEC 14496-3 §4.6.18.4):
#   PCM ядра: ±32768 (int16-единицы). QMF-домен: X = анализ стандарта (множитель 2 внутри
#   формулы), в этом домене заданы e_orig=2^(q+6). Синтез стандарта (1/64 внутри формулы)
#   -> выход в тех же ±32768. Цепочка анализ->синтез -- реконструкция с усилением 1.


class SbrChannelDecoder:
    def __init__(self, sbr):
        self.sbr = sbr
        self.ana = _sbr_AnalysisQmf()
        self.x_low = [[0j] * 40 for _ in range(sbr.k0)]
        self.bw_prev = [0.0] * sbr.n_q
        self.invf_prev = [0] * sbr.n_q
        self.s_index_prev = [0] * sbr.m
        self.g_temp = [[0.0] * sbr.m for _ in range(42)]
        self.q_temp = [[0.0] * sbr.m for _ in range(42)]
        self.idx_noise = 0
        self.idx_sine = 0
        self.e_a_prev1 = -1
        self.num_env_old = 0
        self.t_env_old = 0
        self.first = True

    def _analyze_core(self, core_pcm, h):
        # X_low[40]: слоты 0..7 = overlap (t_HFGen) из последних 8 QMF-слотов прошлого
        # кадра; слоты 8..39 = 32 новых QMF-слота.
        for k in range(self.sbr.k0):
            row = self.x_low[k]
            self.x_low[k] = row[NUM_QMF_SLOTS:NUM_QMF_SLOTS + T_HFGEN] + [0j] * NUM_QMF_SLOTS
        for s in range(NUM_QMF_SLOTS):
            # цикл фиксированного размера (32 слота): оплачен размером на входе кадра,
            # без атомарной накрутки упорства.
            seg = list(core_pcm[s * 32:s * 32 + 32])
            X = self.ana.slot(seg, h)
            for k in range(self.sbr.k0):
                self.x_low[k][T_HFGEN + s] = X[k]

    def analyze_only(self, core_pcm, state=None):
        """Кадр БЕЗ SBR-данных в SBR-потоке: ядро всё равно проходит QMF-анализ (X_low
        обязан быть непрерывным), синтез затем идёт без ВЧ -- число отсчётов не сбивается."""
        h = beast(state)
        h.stress(1, 'sbr.frame.lowonly')
        self._analyze_core(core_pcm, h)

    def decode_frame(self, core_pcm, ch, state=None, env_lin=None, noise_lin=None, frame_index=None):
        """env_lin/noise_lin -- готовый деквант (coupled-пара); иначе SCE-деквант из ch.
        frame_index -- номер кадра в потоке: счётчики шума/синусов выводятся из него и сетки
        кадра (idx_sine=(2*t_env[0])&3, idx_noise=m*(32n+2*t_env[0])&511). При постоянном m
        это тождественно непрерывному декоду и даёт
        точное восстановление после reset(packet_index). None -- счётчики тянутся из прошлого."""
        h = beast(state)
        h.stress(1, "sbr.frame")
        sbr = self.sbr
        hd = sbr.header

        # анализ ядра в единицах int16 (без деления на 32768)
        self._analyze_core(core_pcm, h)

        t_env, t_q, e_a = _sbr_build_time_grid(ch, NUM_TIME_SLOTS, self.e_a_prev1,
                                                 self.num_env_old, h)
        num_env = ch.num_env
        num_noise = ch.num_noise

        patches = _sbr_hf_calc_npatches(sbr, h)
        alpha0, alpha1 = _sbr_hf_inverse_filter(self.x_low, sbr.k0, h)
        bw = _sbr_hf_chirp(ch.invf_mode, self.invf_prev, self.bw_prev, sbr.n_q, h)
        f_noise = _sbr_make_f_noise(list(sbr.f_low), sbr.n_low, sbr.n_q, h)
        x_high = _sbr_hf_generate(self.x_low, sbr, alpha0, alpha1, bw, t_env,
                                    patches, f_noise, h)


        freq_res = [ch.freq_res[0] if ch.freq_res else 1] + list(ch.freq_res)
        if env_lin is None:
            env_lin = _sbr_dequant_env_sce(ch.env, ch.freq_res, sbr.n_low, sbr.n_high,
                                             ch.amp_res, h)
        if noise_lin is None:
            noise_lin = _sbr_dequant_noise_sce(ch.noise, sbr.n_q, h)
        env_facs = [[0.0] * sbr.m] + env_lin
        noise_facs = [[0.0] * sbr.n_q] + noise_lin

        e_curr = _sbr_env_estimate(x_high, sbr, num_env, t_env, freq_res,
                                     hd.interpol_freq, list(sbr.f_low),
                                     list(sbr.f_high), h)
        mapped = _sbr_sbr_mapping(sbr, env_facs, noise_facs, num_env, num_noise,
                                    freq_res, t_env, t_q, e_a, ch.add_harmonic_flag,
                                    ch.add_harmonic, self.s_index_prev,
                                    list(sbr.f_low), list(sbr.f_high), f_noise, h)
        f_tablelim, n_lim = _sbr_make_f_tablelim(sbr, list(sbr.f_low), sbr.n_low,
                                                   patches, hd.limiter_bands, h)
        gain, q_m, s_m = _sbr_sbr_gain_calc(sbr, mapped, e_curr, num_env, e_a,
                                              f_tablelim, n_lim, hd.limiter_gains, h)

        reset = self.first
        if frame_index is not None:
            self.idx_sine = (2 * t_env[0]) & 3
            self.idx_noise = (sbr.m * (32 * frame_index + 2 * t_env[0])) & 511
        Y, self.idx_noise, self.idx_sine = _sbr_hf_assemble(
            x_high, sbr, gain, q_m, s_m, num_env, t_env, e_a,
            hd.smoothing_mode, reset, self.idx_noise, self.idx_sine,
            self.g_temp, self.q_temp, self.t_env_old, h)

        self.bw_prev = bw
        self.invf_prev = list(ch.invf_mode)
        self.s_index_prev = mapped["s_index_last"]
        self.e_a_prev1 = e_a[1]
        self.num_env_old = num_env
        self.t_env_old = t_env[num_env]
        self.first = False
        return Y


    def synthesize(self, x_low_slots, Y, num_env, t_env, state=None):
        """собрать полный QMF-спектр (низ из X_low + верх из Y) и синтезировать в PCM.

        x_low_slots -- x_low этого кадра (kx полос по 40 слотов, offset ENV_ADJ_OFFSET).
        Y -- ВЧ QMF (список слотов, каждый m комплексных для полос kx..kx+m).
        Возвращает список PCM-сэмплов (64 на QMF-слот * 32 = 2048 при удвоенной частоте)."""
        h = beast(state)
        h.stress(1, "sbr.synth")
        if not hasattr(self, "syn"):
            self.syn = _sbr_SynthesisQmf()
        sbr = self.sbr
        kx = sbr.kx
        m = sbr.m
        i_f = NUM_QMF_SLOTS  # 32
        pcm = []
        for i in range(i_f):
            # полный 64-полосный вектор для слота i
            xv = [0j] * 64
            # низкие полосы 0..kx из X_low (offset ENV_ADJ_OFFSET)
            for k in range(kx):
                xv[k] = x_low_slots[k][i + ENV_ADJ_OFFSET]
            # высокие полосы kx..kx+m из Y (Y уже в домене +-32768, как X_low)
            if i < len(Y):
                yrow = Y[i]
                for mm in range(m):
                    if kx + mm < 64:
                        xv[kx + mm] = yrow[mm]
            out64 = self.syn.slot(xv, h)
            pcm.extend(out64)
        return pcm   # X_low/Y и выход синтеза -- в домене ±32768 (усиление цепочки = 1)


    def synthesize_ps(self, x_low_slots, Y, ps_data, ps_module, ps_state=None, state=None):
        """PS-стерео синтез с гибридом, декоррелятором и ВРЕМЕННОЙ ИНТЕРПОЛЯЦИЕЙ матрицы
        по огибающим (num_env). Интерполируются САМИ H_ij (не IID/ICC) линейно между
        границами; первый сегмент стартует от H с последней границы прошлого кадра (ps_state).
        Возвращает (pcm_L, pcm_R)."""
        h = beast(state)
        h.stress(1, "sbr.synth_ps")
        if not hasattr(self, "syn_L"):
            self.syn_L = _sbr_SynthesisQmf()
            self.syn_R = _sbr_SynthesisQmf()
        sbr = self.sbr; kx = sbr.kx; m = sbr.m
        i_f = NUM_QMF_SLOTS
        P = ps_module
        # 1. моно 64-полосный QMF
        qmf=[]
        for i in range(i_f):
            xv=[0j]*64
            for k in range(kx):
                xv[k]=x_low_slots[k][i+ENV_ADJ_OFFSET]
            if i<len(Y):
                yrow=Y[i]
                for mm in range(m):
                    if kx+mm<64: xv[kx+mm]=yrow[mm]
            qmf.append(xv)
        nb=ps_data.nb_iid
        if not nb: nb=20
        # 10 полос: k_to_i_10 = k_to_i_20 // 2 -- то же, что дублирование 10 -> 20 и k_to_i_20.
        # 2. матрицы по огибающим + границы.
        # Если нет параметров (num_env=0, dual-mono) -- единичная матрица (L=R=s), но
        # синтез идёт ТЕМ ЖЕ путём (банки syn_L/syn_R непрерывны). Иначе переключение
        # моно<->стерео на стыке кадров рвёт фазу банка -> провалы амплитуды (AM-щелчки).
        if not ps_data.iid:
            # кадр без параметров (num_env=0): держать последнюю H прошлого кадра -- панорама
            # сохраняется; сброс в единичную матрицу обнулял бы панораму на тихих кадрах.
            if ps_state is not None and ps_state.last_H is not None and len(ps_state.last_H)==nb:
                hold=ps_state.last_H
            else:
                hold=[(1.0,1.0,0.0,0.0)]*nb
            mats=[hold]
            borders=[0,32]
            nenv=1
        else:
            mats=_ps_matrices_per_env(ps_data,P,state=h)   # [env][band]=(h11,h12,h21,h22)
            borders=_ps_env_borders(ps_data)       # [0,...,32]
            nenv=len(mats)
        # стартовая H (с прошлого кадра или первая огибающая)
        if ps_state is not None and ps_state.last_H is not None and len(ps_state.last_H)==nb:
            H_start=ps_state.last_H
        else:
            H_start=mats[0]
        # предвычислить H для каждого слота (интерполяция H_ij по сегментам)
        # сегмент e: слоты [borders[e], borders[e+1]); H идёт от H_prev к mats[e]
        Hslot=[None]*i_f
        H_prev=H_start
        for e in range(nenv):
            lo=borders[e] if e<len(borders) else 32
            hi=borders[e+1] if e+1<len(borders) else 32
            H_target=mats[e]
            span=max(1,hi-lo)
            for s in range(lo,min(hi,i_f)):
                t=(s-lo+1)/span  # 0<t<=1 линейно к target
                Hs=[]
                for b in range(nb):
                    hp=H_prev[b]; ht=H_target[b]
                    Hs.append(tuple(hp[j]+(ht[j]-hp[j])*t for j in range(4)))
                Hslot[s]=Hs
            H_prev=H_target
        # добить хвост
        for s in range(i_f):
            if Hslot[s] is None: Hslot[s]=H_prev
        # сохранить последнюю H
        if ps_state is not None: ps_state.last_H=H_prev
        # 3. гибридные каналы + декоррелятор (с ИСТОРИЕЙ QMF между кадрами)
        prev_qmf=getattr(self,'_ps_prev_qmf',None)
        hyb=_ps_build_hybrid_channels(qmf,kx,prev_qmf,state=h)
        # сохранить хвост текущего кадра для следующего
        self._ps_prev_qmf=[list(qmf[s]) for s in range(max(0,i_f-12),i_f)]
        ktoi=_PS_K_TO_I_10 if nb==10 else _PS_K_TO_I_20
        s_d_cache={}
        for ch_idx in range(71):
            # f_center вычисляется ВНУТРИ декоррелятора из ch_idx (по каналу)
            s_d_cache[ch_idx]=_ps_decorrelate_channel(hyb[ch_idx],ch_idx,state=h)
        # транзиент-гейн по param-полосам (прижимает s_d на атаках)
        tgains=_ps_transient_gains(hyb,ktoi,nb,i_f,state=h)
        # 4. применить интерполированную матрицу по слотам + обратный гибрид (сумма).
        # Структура 6+2+2+61: каналы 0..5->QMF0, 6,7->QMF1, 8,9->QMF2, 10..70->QMF3..63.
        qmfL=[[0j]*64 for _ in range(i_f)]
        qmfR=[[0j]*64 for _ in range(i_f)]
        for ch_idx in range(71):
            p=ktoi[ch_idx]
            if p>=nb: p=nb-1
            chan=hyb[ch_idx]; sd=s_d_cache[ch_idx]; tg=tgains[p]
            if ch_idx<6: qk=0
            elif ch_idx<8: qk=1
            elif ch_idx<10: qk=2
            else: qk=ch_idx-10+3
            for s in range(i_f):
                h11,h12,h21,h22=Hslot[s][p]
                sv=chan[s]; dv=sd[s]*tg[s]
                qmfL[s][qk]+=h11*sv+h21*dv
                qmfR[s][qk]+=h12*sv+h22*dv
        # 5. синтез L/R
        pcmL=[]; pcmR=[]
        for i in range(i_f):
            pcmL.extend(self.syn_L.slot(qmfL[i],h))
            pcmR.extend(self.syn_R.slot(qmfR[i],h))
        return (pcmL, pcmR)   # ISO-синтез уже в домене ±32768
