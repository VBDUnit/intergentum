# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоковый декодер AAC (LC, HE v1, HE v2) по пакетам контейнера и кодек в реестре."""
from .decoder import (_aac_AacConfig, _aac_AacDecoder, _aac__BitReader, _aac__bits_reader, _aac__roles, _aac_parse_asc)
from .dequant import (_aac_Lcg)
from .imdct import (_aac_AacFilterbank)
from .ps import (_ps_Data, _ps_State, _ps_parse)
from .sbr.bitstream import (_sbr_SbrState, _sbr_parse_sbr_extension_data)
from .sbr.channel import (SbrChannelDecoder)
from .sbr.hf import (_sbr_dequant_coupled)
from .syntax import (_aac_parse_raw_data_block)
from ...core.common import (DEFAULT, MalformedError, UnsupportedError)
from ...registry import (Codec)
from ...stream.base import (_STREAM_PACKET_SOFT, _StreamDecoder)

# --------------------------------------------------------------------------- AAC
_AAC_PNS_SEED = 523124044


class _AacStream(_StreamDecoder):
    """AAC-LC / HE-AAC v1 (SBR, моно и стерео с coupling) / HE-AAC v2 (PS) по пакетам."""
    codec = 'aac'

    def __init__(self, config, limits=DEFAULT, state=None, on_error='raise'):
        super().__init__(limits, state, on_error)
        h = self._h
        h.touch('stream.open.aac')
        cfg = config if isinstance(config, _aac_AacConfig) else _aac_parse_asc(bytes(config), h, limits)
        if not cfg.frame_length_1024:
            raise UnsupportedError('AAC: 960-sample frames not supported')
        self._cfg = cfg
        core = cfg.core_rate
        self._sbr_active = cfg.sbr_present
        self._sbr_possible = cfg.sbr_present or core <= 24000       # неявный SBR (§5.3)
        self._ps_active = cfg.ps_present and cfg.channels == 1
        self._ps_possible = cfg.channels == 1 and self._sbr_possible
        self.sample_format = 's16'
        self.max_packet_samples = 2048 if self._sbr_possible else 1024
        self.max_channels = 2 if self._ps_possible else cfg.channels
        self._apply_props()
        self._declare_shape()
        # кортизол за состояние (грубо, в сторону опасности): ядро ~32К/канал; SBR ~160К/канал
        # (X_low, QMF-буферы, сглаживание); PS ~320К (гибрид 71 канал, декоррелятор, 2 синтеза).
        est = 32768 * cfg.channels
        if self._sbr_possible:
            est += 163840 * cfg.channels
        if self._ps_possible:
            est += 327680
        self._charge(est, 'stream.state.aac')
        self._reset_state()

    def _apply_props(self):
        cfg = self._cfg
        self.sample_rate = cfg.core_rate * 2 if self._sbr_active else cfg.core_rate
        self.channels = 2 if self._ps_active else cfg.channels
        self.channel_roles = list(_aac__roles(self.channels))
        self.delay_samples = 384 if self._ps_active else 0
        if self._sbr_active or self._sbr_possible:
            self.preroll_packets = _AAC_SBR_PREROLL
            self.preroll_exact = False
            self.preroll_note = _AAC_SBR_PREROLL_NOTE
        else:
            self.preroll_packets = 1
            self.preroll_exact = True
            self.preroll_note = ('AAC-LC: 1 пакет (перекрытие окна MDCT); бит в бит, если reset() '
                                 'получает packet_index (шум PNS детерминирован номером пакета).')

    def _extra_info(self):
        return {'core_rate': self._cfg.core_rate, 'sbr': self._sbr_active, 'ps': self._ps_active,
                'sbr_possible': self._sbr_possible, 'ps_possible': self._ps_possible}

    def _reset_state(self):
        cfg = self._cfg
        dec = _aac_AacDecoder.__new__(_aac_AacDecoder)
        dec.config = cfg
        dec.sample_rate = cfg.core_rate
        dec.channels = cfg.channels
        dec.sbr_present = cfg.sbr_present
        dec.sbr_payload_seen = False
        dec.core_rate = cfg.core_rate
        dec._limits = self._limits
        dec._fb = [_aac_AacFilterbank() for _ in range(cfg.channels)]
        dec._rng = _aac_Lcg()
        self._core = dec
        old = getattr(self, '_sbrst', None)
        if old is not None:
            old.reset_deltas()                   # таблицы частот сохраняем, базы дельт -- сброс
        self._sbrst = old
        self._sbrdec = None
        ps = getattr(self, '_psst', None)
        if ps is None:
            self._psst = _ps_State()
        else:
            ps.reset_deltas()

    def _activate(self, sbr=None, ps=None):
        changed = False
        if sbr and not self._sbr_active:
            if not self._sbr_possible:
                raise MalformedError('AAC: SBR payload in a stream where SBR is impossible (core %d Hz)' % self._cfg.core_rate)
            self._sbr_active = True
            changed = True
        if ps and not self._ps_active:
            if not self._ps_possible:
                raise MalformedError('AAC: PS payload in a non-mono or non-SBR stream')
            self._ps_active = True
            changed = True
        if changed:
            self._apply_props()
            self._fmt_changed = True

    def _conceal_len(self):
        return 2048 if self._sbr_active else 1024

    def _update_settled(self):
        self._since += 1
        if not self._sbr_active:
            self._settled = self._since >= 2             # перекрытие окна MDCT: второй кадр точен
            return
        st = self._sbrst
        ok = st is not None and st.header is not None and st.hdr_fresh and all(st.ok[:2 * self._cfg.channels])
        if ok and self._ps_active:
            ok = self._psst.hdr_fresh and self._psst.iid_ok and self._psst.icc_ok
        self._good = self._good + 1 if ok else 0
        self._settled = self._good >= (_AAC_PS_TAIL if self._ps_active else _AAC_SBR_TAIL) and self._since >= 2

    def _make_sbrdecs(self, st):
        """Декодеры SBR по каналам. Если до заголовка работал «безголовый» режим -- передаём
        им накопленные историю анализа/синтеза и X_low (нет разрыва на приходе заголовка)."""
        old = self._sbrdec
        decs = [SbrChannelDecoder(st) for _ in range(self._cfg.channels)]
        if old is not None:
            for d, o in zip(decs, old):
                d.ana = o.ana
                if hasattr(o, 'syn'):
                    d.syn = o.syn
                if hasattr(o, 'syn_L'):
                    d.syn_L, d.syn_R = o.syn_L, o.syn_R
                for k in range(min(st.k0, len(o.x_low))):
                    d.x_low[k] = o.x_low[k]
        return decs

    def _lowband_only(self, pcm, h):
        """Кадр без разобранного ВЧ (нет SBR-данных или ещё нет заголовка): ядро проходит QMF
        -- непрерывность X_low и синтеза сохраняется, отсчётов 2048, как у SBR-кадра."""
        cfg = self._cfg
        if self._sbrdec is None:
            if self._sbrst is not None and self._sbrst.header is not None:
                self._sbrdec = self._make_sbrdecs(self._sbrst)
            else:
                self._sbrdec = [_sbr_headerless_decoder() for _ in range(cfg.channels)]
        outs = []
        for c in range(cfg.channels):
            d = self._sbrdec[c]
            d.analyze_only(pcm[c], h)
            outs.append(d.synthesize(d.x_low, [], 0, None, state=h))
        if self._ps_active:
            pd = _ps_Data()
            pd.nb_iid = 20
            pd.nb_icc = 20
            d = self._sbrdec[0]
            l, r = d.synthesize_ps(d.x_low, [], pd, None, ps_state=self._psst, state=h)
            return 'f', [l, r], 2048
        return 'f', outs, 2048

    def _decode_packet(self, packet, h):
        cfg = self._cfg
        core = self._core
        idx = self._packet_index
        core._rng.state = (_AAC_PNS_SEED + idx * 2654435761) & 4294967295   # PNS от номера пакета
        br = _aac__BitReader(packet)
        elems = _aac_parse_raw_data_block(br, cfg, h)
        chans = core._elems_channels(elems, h)
        pcm = core._synthesize(chans, h)
        payload = getattr(elems, 'sbr_payload', None)
        if payload:
            self._activate(sbr=True)
            if self._sbrst is None:
                self._sbrst = _sbr_SbrState(cfg.core_rate)
            st = self._sbrst
            frame, _u = _sbr_parse_sbr_extension_data(_aac__bits_reader(payload), st,
                                                      cfg.channels == 2, False, len(payload), h)
            if st.header is None:
                # заголовок SBR ещё не приходил (открыли/перемотали в середину: кодеры шлют его не
                # в каждом кадре). ВЧ разобрать нечем -> ядро через QMF без ВЧ, 2048 отсчётов.
                return self._lowband_only(pcm, h)
            if self._sbrdec is None or self._sbrdec[0].sbr is not st or getattr(self._sbrdec[0], '_headerless', False):
                self._sbrdec = self._make_sbrdecs(st)
            decs = self._sbrdec
            if cfg.channels == 2:
                c0, c1 = frame.channels
                if frame.coupling:
                    eL, eR, nL, nR = _sbr_dequant_coupled(c0, c1, st.n_low, st.n_high, st.n_q, c0.amp_res, h)
                    Y0 = decs[0].decode_frame(pcm[0], c0, h, env_lin=eL, noise_lin=nL, frame_index=idx)
                    Y1 = decs[1].decode_frame(pcm[1], c1, h, env_lin=eR, noise_lin=nR, frame_index=idx)
                else:
                    Y0 = decs[0].decode_frame(pcm[0], c0, h, frame_index=idx)
                    Y1 = decs[1].decode_frame(pcm[1], c1, h, frame_index=idx)
                return 'f', [decs[0].synthesize(decs[0].x_low, Y0, c0.num_env, None, state=h),
                             decs[1].synthesize(decs[1].x_low, Y1, c1.num_env, None, state=h)], 2048
            c0 = frame.channels[0]
            Y = decs[0].decode_frame(pcm[0], c0, h, frame_index=idx)
            ps_bits = getattr(frame, 'ps_payload', None)
            has_ps = bool(ps_bits) and len(ps_bits) >= 2 and ps_bits[0] * 2 + ps_bits[1] == 2
            if has_ps:
                self._activate(ps=True)
                pd = _ps_parse(_aac__bits_reader(ps_bits[2:]), self._psst, h)
            elif self._ps_active:
                pd = _ps_Data()                  # PS уже идёт, в кадре данных нет: держим параметры
                pd.nb_iid = 20
                pd.nb_icc = 20
            if self._ps_active:
                l, r = decs[0].synthesize_ps(decs[0].x_low, Y, pd, None, ps_state=self._psst, state=h)
                return 'f', [l, r], 2048
            return 'f', [decs[0].synthesize(decs[0].x_low, Y, c0.num_env, None, state=h)], 2048
        if self._sbr_active:
            # SBR-поток, в кадре SBR-данных нет: ядро через QMF без ВЧ -- 2048 отсчётов, не 1024
            return self._lowband_only(pcm, h)
        if self._sbr_possible and not self._sbr_active:
            # первый кадр без SBR: неявного SBR в потоке нет (ISO: он есть с первого кадра).
            # Уточняем свойства (разогрев LC); max_packet_samples не сужаем -- буферы уже выданы.
            self._sbr_possible = False
            self._ps_possible = False
            self._apply_props()
        return 'f', pcm, 1024


class _sbr__HeaderlessState:
    """Заглушка таблиц SBR до прихода заголовка: все 32 полосы ядра -- «низ» (kx=k0=32), ВЧ нет."""
    header = None
    k0 = 32
    kx = 32
    m = 0
    n_q = 1


def _sbr_headerless_decoder():
    d = SbrChannelDecoder(_sbr__HeaderlessState())
    d._headerless = True
    return d


# Разогрев SBR/PS после reset (типичная оценка, не гарантия)
_AAC_SBR_PREROLL = 16

_AAC_SBR_TAIL = 8      # кадров подряд с достоверными базами дельт SBR -> выход бит в бит (при 7 бывает +-1)

_AAC_PS_TAIL = 8       # то же для PS: хвосты декоррелятора и удержания матрицы H

_AAC_SBR_PREROLL_NOTE = (
    'HE-AAC (SBR/PS): фиксированного числа пакетов, после которого выход гарантированно бит в бит, '
    'не существует -- восстановление зависит от кодера: базы дельта-кодирования огибающих во '
    'времени восстанавливаются только кадром с частотной дельтой, а режимы SBR/PS -- только '
    'свежим заголовком после перемотки. Точный признак -- chunk.settled (и dec.settled): '
    'поднимается, когда после reset пришли свежие заголовки SBR и PS, все цепочки дельт (огибающие '
    'и шум SBR по каналам, IID/ICC PS) восстановлены и прошло 8 кадров хвоста. При settled выход '
    'совпадает с непрерывным декодом, кроме редких +-1 LSB -- затухающего хвоста рекурсивного '
    'сглаживания. Пакетов от reset до settled обычно 12-16 (период заголовков у кодера). '
    'preroll_packets = 16 -- типичная оценка, не гарантия. До settled выход осмысленный (ядро '
    'точно, ВЧ -- с устаревшими базами). reset(packet_index=n) восстанавливает счётчики шума/синусов '
    'SBR и шум PNS точно; без него ВЧ-шум идёт с другой фазой (энергия та же). Заголовок SBR -- '
    'конфигурация, reset его сохраняет; до первого заголовка выход -- ядро без ВЧ той же длины.')


class AacCodec(Codec):
    name = 'aac'
    stream_class = _AacStream

    def probe_stream(self, config, first_packet, h, limits=DEFAULT):
        cfg = config if isinstance(config, _aac_AacConfig) else _aac_parse_asc(bytes(config), h, limits)
        sbr = cfg.sbr_present
        ps = cfg.ps_present and cfg.channels == 1
        if first_packet is not None:
            with h.scope():
                h.fear_value(len(first_packet), _STREAM_PACKET_SOFT['aac'], 1024, 'stream.packet')
                elems = _aac_parse_raw_data_block(_aac__BitReader(bytes(first_packet)), cfg, h)
                pl = getattr(elems, 'sbr_payload', None)
                if pl and (cfg.core_rate <= 24000 or sbr):
                    sbr = True
                    st = _sbr_SbrState(cfg.core_rate)
                    try:
                        fr, _u = _sbr_parse_sbr_extension_data(_aac__bits_reader(pl), st, cfg.channels == 2, False, len(pl), h)
                        pb = getattr(fr, 'ps_payload', None)
                        if cfg.channels == 1 and pb and len(pb) >= 2 and pb[0] * 2 + pb[1] == 2:
                            ps = True
                    except MalformedError:
                        pass
        d = _AacStream.__new__(_AacStream)
        _StreamDecoder.__init__(d, limits, h, 'raise')
        d._cfg = cfg
        d._sbr_active = sbr
        d._sbr_possible = sbr or cfg.core_rate <= 24000
        d._ps_active = ps
        d._ps_possible = cfg.channels == 1 and d._sbr_possible
        d.max_packet_samples = 2048 if d._sbr_possible else 1024
        d.max_channels = 2 if d._ps_possible else cfg.channels
        d._apply_props()
        d._declare_shape()
        return d.info()
