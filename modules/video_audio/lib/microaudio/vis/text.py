# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовая спектрограмма: звук -> сетка цифр, которую читает модель без зрения.

Строка -- срез времени (метка времени в начале строки), столбец -- полоса частот, цифра -- уровень.
Сетка строится прямо из спектра, без промежуточной картинки:

- полосы логарифмические; при музыкальной раскладке (нижняя граница -- нота, целое число полутонов
  на полосу) полосы выровнены по нотам, а группы через '|' -- октавы от C;
- разрешение по частоте переменное: низкие полосы считаются длинным окном FFT, средние -- средним,
  высокие -- коротким (как слух: внизу точнее по частоте, вверху -- по времени);
- значение ячейки -- максимум энергии полосы по кадрам среза (атаки не размазываются), энергия
  нормирована так, что синус полной шкалы = 0 дБ;
- цифра: 9 -- в пределах одного шага от потолка, каждая ступень вниз -- ещё шаг (по умолчанию 6 дБ),
  '.' -- тише десяти шагов; потолок -- самая громкая ячейка (auto) или заданный уровень (fixed);
- справа от сетки -- подпорки: громкость среза, баланс L/R, сильнейшие тональные пики нотами,
  отметка начала нового звука; в шапке -- оценка темпа.

Режим 'chroma': 12 столбцов -- классы высоты C..B (все октавы сложены), уровни относительно
сильнейшего класса в срезе; для гармонии и аккордов.

ВЕГЕТАТИВКА: touch на render; страх за абсурдные rows/columns/fft_size; каждый кадр FFT оплачивается;
кортизол -- моно-копия окна анализа и хранилище кадров для атак (снимаются по выходе), текст --
живёт с результатом.
"""
import array
import itertools
import math
import operator
from ..core.common import ArgumentError, DEFAULT, Sound, Track, beast
from ..dsp.fft import rfft
from .visualizer import AudioVisualizer, _VisSource, _vis_window

_TXT_NOTES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
_TXT_CHROMA_RULER = ('C', 'c', 'D', 'd', 'E', 'F', 'f', 'G', 'g', 'A', 'a', 'B')
_TXT_MAINLOBE = 3          # полуширина главного лепестка окна Блэкмана, бинов
_TXT_FLUX_BANDS = 8        # грубые полосы для поиска атак
_TXT_MAX_SMALL_FRAMES = 8000
_TXT_EPS = 1e-20
_TXT_TITLES = {
    'spectrum': 'ASCII spectrogram of a sound. Each row is a moment in time, each column is a frequency band '
                '(low to high), each digit is the intensity (0 = quiet, 9 = loud, "." = silence). '
                'It may be music, speech, other sounds, or a mix of them; try to work out which. '
                'The header lines starting with "#" explain the details.',
    'chroma': 'ASCII chromagram of a sound. Each row is a moment in time, each column is a musical pitch class '
              '(C to B, all octaves together), each digit is how strongly that note sounds (0 = weak, 9 = strongest, '
              '"." = absent). It may be music, speech, other sounds, or a mix of them; try to work out which. '
              'The header lines starting with "#" explain the details.',
}
_TXT_FOOTERS = {'spectrum': 'End of spectrogram.', 'chroma': 'End of chromagram.'}


def _txt_midi(f):
    return 69.0 + 12.0 * math.log2(f / 440.0)


def _txt_note_name(m):
    k = int(round(m))
    return '%s%d' % (_TXT_NOTES[k % 12], k // 12 - 1)


def _txt_midi_name(nm):
    k = 2 if len(nm) > 1 and nm[1] == '#' else 1
    return _TXT_NOTES.index(nm[:k]) + 12 * (int(nm[k:]) + 1)


def _txt_db(e):
    return 10.0 * math.log10(e + _TXT_EPS)


def _txt_time(sec, nd=2):
    mm = int(sec // 60)
    if nd == 3:
        return '%d:%06.3f' % (mm, sec - mm * 60)
    return '%d:%05.2f' % (mm, sec - mm * 60)


class _TxtTier:
    """Одно разрешение STFT: окно, нормировка, кадры по центрам."""
    __slots__ = ('n', 'win', 'norm', 'cum_w', 'hop', 'centers', 'row_of', 'f_lo', 'f_hi', 'band_bins', 'cache', 'gated')

    def __init__(self, n):
        self.n = n
        self.win = _vis_window('blackman', n)
        e = sum(v * v for v in self.win)
        self.norm = 4.0 / (n * e)              # синус амплитуды A -> сумма мощности по лепестку = A^2
        self.cum_w = [0.0] + list(itertools.accumulate(v * v for v in self.win))
        self.gated = False
        self.hop = 0
        self.centers = []
        self.row_of = []
        self.f_lo = 0.0
        self.f_hi = 0.0
        self.band_bins = []                    # [(column, b_lo, b_hi)] -- полосы этого разрешения
        self.cache = {}


class TextSpectrogram:
    """Спектрограмма текстом для чтения моделью.

    render(audio, rows=None, row_ms=None, start_ms=None, end_ms=None, channel=-1, state=None,
           limits=DEFAULT) -> (text, meta)
      audio: Sound, Track или список Track; channel=-1 -- все каналы, сведённые в моно; N -- один канал.
      rows / row_ms: число строк (срезов времени) или длительность строки; по умолчанию 64 строки.
      text: шапка (строки с '# ') + линейка + сетка; meta: те же данные структурой.

    Свойства (ставятся до render):
      mode         'spectrum' | 'chroma'
      columns      число полос частот (spectrum), по умолчанию 32
      min_freq, max_freq  границы оси частот, по умолчанию C2 (65.41 Гц) .. C10 (16744 Гц):
                   8 октав по 4 полосы (3 полутона на полосу)
      group        полос в группе между '|'; None -- октава, если раскладка позволяет; 0 -- без групп
      db_step      дБ на ступень цифры (spectrum), по умолчанию 6
      chroma_step  дБ на ступень цифры (chroma), по умолчанию 3
      db_mode      'auto' (потолок -- самая громкая ячейка) | 'fixed' (потолок -- db_ceiling дБFS)
      db_ceiling   потолок для 'fixed', по умолчанию 0
      fft_size     среднее окно FFT; 0 -- по частоте дискретизации (~93 мс)
      peaks        сколько тональных пиков писать в строке (0 -- столбца нет), по умолчанию 3
      musical      False (по умолчанию) -- всё в герцах, без нот: модель не наводится на мысль, что это
                   музыка (речь, шум, что угодно); True -- линейка октав от C, тоны и сводка нотами, темп в BPM
      peak_format  None -- по musical ('note' или 'hz') | 'note' (A4) | 'hz' (440) | 'both' (A4:440)
      loudness, balance, onsets, tempo  -- включение подпорок (по умолчанию все True)
      verbose      False -- короткая шапка (по умолчанию); True -- полная, с границами полос и потолком в дБ
      fence        True -- линейка и сетка внутри блока ```text ... ``` (граница данных для модели)
      notes_summary  True -- под сеткой список нот: начало, нота, длительность (готовая транскрипция)
      title        первая строка текста (None -- стандартная по режиму, '' -- без неё)
      footer       последняя строка текста (None -- стандартная по режиму, '' -- без неё)
    """

    def __init__(self):
        self.mode = 'spectrum'
        self.columns = 32
        self.min_freq = 440.0 * 2.0 ** ((36 - 69) / 12.0)      # C2
        self.max_freq = 440.0 * 2.0 ** ((132 - 69) / 12.0)     # C10
        self.group = None
        self.db_step = 6.0
        self.chroma_step = 3.0
        self.db_mode = 'auto'
        self.db_ceiling = 0.0
        self.fft_size = 0
        self.peaks = 3
        self.peak_format = None
        self.musical = False
        self.loudness = True
        self.balance = True
        self.onsets = True
        self.tempo = True
        self.title = None
        self.footer = None
        self.verbose = False
        self.fence = True
        self.notes_summary = False
        self.profile = 'auto'
        self.tones_level = True
        self.onset_list = None
        self.bands_per_octave = None
        self.width = None
        self.pitch_events = False
        self.loudness_line = None

    # ------------------------------------------------------------------ проверки
    def _check_props(self):
        if self.mode not in ('spectrum', 'chroma'):
            raise ArgumentError("mode must be 'spectrum' or 'chroma'")
        if self.db_mode not in ('auto', 'fixed'):
            raise ArgumentError("db_mode must be 'auto' or 'fixed'")
        if self.peak_format not in (None, 'note', 'hz', 'both'):
            raise ArgumentError("peak_format must be None, 'note', 'hz' or 'both'")
        for nm in ('columns', 'peaks', 'fft_size'):
            v = getattr(self, nm)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ArgumentError('%s must be int >= 0' % nm)
        if self.columns < 1:
            raise ArgumentError('columns must be >= 1')
        fs = self.fft_size
        if fs and (fs < 64 or fs & (fs - 1)):
            raise ArgumentError('fft_size must be 0 or a power of two >= 64')
        g = self.group
        if g is not None and (not isinstance(g, int) or isinstance(g, bool) or g < 0):
            raise ArgumentError('group must be None or int >= 0')
        for nm in ('min_freq', 'max_freq', 'db_step', 'chroma_step', 'db_ceiling'):
            v = getattr(self, nm)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                raise ArgumentError('%s must be a finite number' % nm)
        if self.min_freq <= 0 or self.max_freq <= self.min_freq:
            raise ArgumentError('need 0 < min_freq < max_freq')
        if self.db_step <= 0 or self.chroma_step <= 0:
            raise ArgumentError('db_step and chroma_step must be > 0')
        for nm in ('title', 'footer'):
            v = getattr(self, nm)
            if v is not None and not isinstance(v, str):
                raise ArgumentError('%s must be None or str' % nm)
        if self.profile not in ('auto', 'music', 'short'):
            raise ArgumentError("profile must be 'auto', 'music' or 'short'")
        bpo = self.bands_per_octave
        if bpo is not None and (not isinstance(bpo, int) or isinstance(bpo, bool) or not 1 <= bpo <= 48):
            raise ArgumentError('bands_per_octave must be None or int 1..48')
        for nm in ('onset_list', 'width', 'loudness_line'):
            v = getattr(self, nm)
            if v is not None and not isinstance(v, bool):
                raise ArgumentError('%s must be None or bool' % nm)
        for nm in ('loudness', 'balance', 'onsets', 'tempo', 'verbose', 'fence', 'notes_summary', 'musical',
                   'tones_level', 'pitch_events'):
            if not isinstance(getattr(self, nm), bool):
                raise ArgumentError('%s must be bool' % nm)

    # ------------------------------------------------------------------ раскладка полос
    def _layout(self, nyq):
        """-> (edges, semis, aligned_midi, group). edges -- границы полос, обрезанные Найквистом."""
        if self.mode == 'chroma':
            lo = 440.0 * 2.0 ** ((36 - 69) / 12.0)
            hi = min(440.0 * 2.0 ** ((108 - 69) / 12.0), nyq)
            if hi <= lo:
                hi = nyq
                lo = hi / 2.0
            semis = 3.0
            k = max(1, int(math.ceil(12.0 * math.log2(hi / lo) / semis)))
            edges = [lo * 2.0 ** ((i * semis - 0.5) / 12.0) for i in range(k + 1)]
            edges[-1] = min(edges[-1], nyq)
            return edges, semis, None, 0
        cols = self.columns
        lo, hi = float(self.min_freq), float(self.max_freq)
        semis = 12.0 * math.log2(hi / lo) / cols
        edges = [lo * (hi / lo) ** (i / cols) for i in range(cols + 1)]
        keep = 0
        while keep < cols and edges[keep] < nyq:
            keep += 1
        if keep == 0:
            raise ArgumentError('min_freq %.1f Hz is above the Nyquist frequency %.1f Hz' % (lo, nyq))
        edges = edges[:keep + 1]
        if edges[-1] > nyq:
            edges[-1] = nyq
        m0 = _txt_midi(lo)
        aligned = None
        si = round(semis)
        if abs(semis - si) < 0.01 and si >= 1 and abs(m0 - round(m0)) < 0.05:
            aligned = int(round(m0))
            q = 2.0 ** (-0.5 / 12.0)                 # полоса нот -- от четверти тона ниже первой ноты
            edges = [f * q for f in edges]
        g = self.group
        if g is None:
            g = 0
            bpo = 12.0 / semis
            if aligned is not None and 12 % si == 0:
                g = 12 // si
            elif abs(bpo - round(bpo)) < 0.01 and round(bpo) >= 1:
                g = int(round(bpo))
        return edges, semis, aligned, g

    # ------------------------------------------------------------------ основной проход
    def render(self, audio, rows=None, row_ms=None, start_ms=None, end_ms=None, channel=-1,
               state=None, limits=DEFAULT):
        """См. описание класса. Профиль 'short' (звук < 500 мс без rows/row_ms при profile='auto'):
        окно FFT ~11 мс, строки по 2 мс (до 150 мс длины, дальше 75..150 строк), ступень 7 дБ, без темпа."""
        self._check_props()
        saved = {k: getattr(self, k) for k in ('columns', 'db_step', 'tempo', 'fft_size', 'onset_list')}
        try:
            return self._render(audio, rows, row_ms, start_ms, end_ms, channel, state, limits)
        finally:
            for k, v in saved.items():
                setattr(self, k, v)

    def _render(self, audio, rows, row_ms, start_ms, end_ms, channel, state, limits):
        h = beast(state, limits)
        h.touch('vis.text')
        h.fear_value(self.columns, 512, 4, 'vis.text.columns')
        h.fear_value(self.peaks, 64, 1, 'vis.text.peaks')
        tracks = AudioVisualizer._tracks_of(None, audio)
        if not tracks:
            raise ArgumentError('audio has no tracks')
        h.fear_value(len(tracks), 256, 1, 'vis.channels', power=3)
        if not isinstance(channel, int) or isinstance(channel, bool):
            raise ArgumentError('channel must be int')
        if channel >= 0:
            if channel >= len(tracks):
                raise ArgumentError('channel %d out of range (have %d)' % (channel, len(tracks)))
            sel = [tracks[channel]]
        else:
            sel = tracks
        sr = sel[0].sample_rate
        for t in sel:
            if not isinstance(t, Track):
                raise ArgumentError('audio must contain Track objects')
            if t.sample_rate != sr:
                raise ArgumentError('all channels must share one sample rate')
        total = min(t.sample_count for t in sel)
        i0 = AudioVisualizer._ms_to_index(start_ms, sr, total, 0)
        i1 = AudioVisualizer._ms_to_index(end_ms, sr, total, total)
        n = i1 - i0
        if n <= 0:
            raise ArgumentError('empty time range')
        prof = self.profile
        if prof == 'auto':
            prof = 'short' if (rows is None and row_ms is None and n < 0.5 * sr) else 'music'
        self._prof = prof
        if prof == 'short':
            if rows is None and row_ms is None:
                dur_ms = n * 1000.0 / sr
                if dur_ms <= 150.0:
                    row_ms = 2.0
                else:
                    rows = int(min(150, max(75, math.ceil(dur_ms / 2.0))))
            if not self.fft_size:
                self.fft_size = 1 << max(6, int(round(math.log2(sr * 0.0107))))
            if self.db_step == 6.0:
                self.db_step = 7.0
            self.tempo = False
            if self.onset_list is None:
                self.onset_list = True
        if self.bands_per_octave:
            octs = math.log2(self.max_freq / self.min_freq)
            self.columns = max(1, int(round(octs * self.bands_per_octave)))
            h.fear_value(self.columns, 512, 4, 'vis.text.columns')
        nrows = self._rows(rows, row_ms, n, sr, h)
        nyq = sr / 2.0
        extra = audio.extra if isinstance(audio, Sound) else {}
        self._view = (Sound(sel, extra=extra), i0 * 1000.0 / sr, i1 * 1000.0 / sr)

        # разрешения: короткое / среднее / длинное
        mid = self.fft_size or (1 << max(6, int(round(math.log2(sr * 0.093)))))
        h.fear_value(mid, 65536, 1024, 'vis.text.fft_size')
        # длинное окно -- не длиннее ~2.5 строк: иначе низы «протекают» в соседние строки
        big = mid * 2
        while big < mid * 4 and big * 2 <= 2.5 * n / nrows:
            big *= 2
        tiers = [_TxtTier(max(64, mid // 4)), _TxtTier(mid), _TxtTier(big)]
        tiers[0].gated = tiers[1].gated = tiers[2].gated = True
        edges, semis, aligned, group = self._layout(nyq)
        ratio = 2.0 ** (semis / 12.0) - 1.0
        # окно годится для полосы, если весь главный лепесток не шире полосы
        thr_small = 2 * _TXT_MAINLOBE * sr / (tiers[0].n * ratio)
        thr_mid = 2 * _TXT_MAINLOBE * sr / (tiers[1].n * ratio)
        tiers[0].f_lo, tiers[0].f_hi = thr_small, nyq
        tiers[1].f_lo, tiers[1].f_hi = thr_mid, thr_small
        tiers[2].f_lo, tiers[2].f_hi = 0.0, thr_mid
        ncols = len(edges) - 1
        for c in range(ncols):
            lo, hi = edges[c], edges[c + 1]
            fc = math.sqrt(lo * hi)
            t = tiers[0] if fc >= thr_small else (tiers[1] if fc >= thr_mid else tiers[2])
            bw = sr / t.n
            b_lo = int(math.ceil(lo / bw))
            b_hi = int(math.ceil(hi / bw))
            if b_hi <= b_lo:                                  # полоса уже бина -- ближайший бин
                b_lo = int(round(fc / bw))
                b_hi = b_lo + 1
            t.band_bins.append((c, b_lo, min(b_hi, t.n // 2 + 1)))

        row_len = n / nrows
        want_flux = self.onsets or self.tempo
        sm = tiers[0]
        sm.hop = max(sm.n // 2, -(-n // _TXT_MAX_SMALL_FRAMES))
        tiers[1].hop = max(tiers[1].n // 4, int(row_len / 4) or 1)
        tiers[2].hop = max(tiers[2].n // 4, int(row_len / 2) or 1)
        pk_lo = edges[0]
        pk_hi = min(edges[-1], 5000.0)                     # выше -- тона не ноты, а шум и призвуки
        need_peaks = self.peaks > 0 or self.mode == 'chroma' or self.onsets or self.notes_summary
        active = []
        for t in tiers:
            used = bool(t.band_bins) or (need_peaks and t.f_hi > pk_lo and t.f_lo < pk_hi) or (t is sm and want_flux)
            if not used:
                continue
            k = max(1, -(-n // t.hop))
            t.centers = [i0 + t.hop // 2 + j * t.hop for j in range(k)]
            t.centers = [c for c in t.centers if c < i1] or [i0 + n // 2]
            t.row_of = [min(nrows - 1, (c - i0) * nrows // n) for c in t.centers]
            active.append(t)
        total_frames = sum(len(t.centers) for t in active)
        h.stress(sum(len(t.centers) * t.n * t.n.bit_length() for t in active), 'vis.text.fft')

        with h.scope():
            pad = tiers[2].n // 2
            m_lo = max(0, i0 - pad)
            m_hi = min(total, i1 + pad)
            mono, row_e, ch_e = self._mix(sel, m_lo, m_hi, i0, i1, nrows, n, h)
            h.charge(total_frames * 64 + nrows * (ncols + 24) * 8, 'vis.text.frames')
            cells = [[-400.0] * ncols for _ in range(nrows)]
            row_peaks = [[] for _ in range(nrows)]
            flux_bins = None
            flux_frames = []
            if want_flux:
                bw = sr / sm.n
                f_hi = min(nyq, 16000.0)
                f_lo = min(60.0, f_hi / 4.0)
                fe = [f_lo * (f_hi / f_lo) ** (i / _TXT_FLUX_BANDS) for i in range(_TXT_FLUX_BANDS + 1)]
                flux_bins = []
                for i in range(_TXT_FLUX_BANDS):
                    a = int(fe[i] / bw)
                    b = max(a + 1, int(fe[i + 1] / bw))
                    flux_bins.append((a, min(b, sm.n // 2 + 1)))
            if want_flux:                                     # кадр до начала окна -- опора для первой атаки
                P = self._spec(sm, i0 - sm.hop // 2, mono, m_lo, h)[0]
                flux_frames.append((i0 - sm.hop // 2, [_txt_db(sum(P[a:b])) for (a, b) in flux_bins]))
            by_row = []
            for t in active:
                lst = [[] for _ in range(nrows)]
                for j, r in enumerate(t.row_of):
                    lst[r].append(j)
                by_row.append(lst)
            for r in range(nrows):
                rc = i0 + int((r + 0.5) * row_len)
                for ti, t in enumerate(active):
                    idx = by_row[ti][r]
                    if not idx:                                   # срез короче шага -- ближайший кадр
                        idx = [self._nearest(t.centers, rc)]
                    acc = None
                    wsum = 0.0
                    ra = i0 + r * n // nrows
                    rb = i0 + (r + 1) * n // nrows
                    for j in idx:
                        P, ce = self._frame(t, j, mono, m_lo, h)
                        if t is sm and want_flux and by_row[ti][r]:
                            flux_frames.append((t.centers[j], [_txt_db(sum(P[a:b])) for (a, b) in flux_bins]))
                        g = self._gate(t, t.centers[j], ce, ra, rb) if t.gated else 1.0
                        if g <= 0.0:
                            continue
                        for (c, a, b) in t.band_bins:
                            d = _txt_db(sum(P[a:b]) * g)
                            if d > cells[r][c]:
                                cells[r][c] = d
                        if need_peaks:
                            Pg = P if g == 1.0 else [x * g for x in P]
                            acc = Pg if acc is None else list(map(operator.add, acc, Pg))
                            wsum += 1.0
                    last = idx[-1]
                    t.cache = {last: t.cache[last]} if last in t.cache else {}
                    if need_peaks and acc is not None:
                        inv = 1.0 / wsum
                        lo = max(pk_lo, t.f_lo)
                        hi = min(pk_hi, t.f_hi)
                        if hi > lo:
                            self._peaks(acc, inv, t, sr, lo, hi, row_peaks[r])

            # потолок, пол
            gmax = max((max(rw) for rw in cells), default=-400.0) if ncols else -400.0
            if self.mode == 'spectrum':
                ceil_ = gmax if self.db_mode == 'auto' else float(self.db_ceiling)
                step = float(self.db_step)
            else:
                allp = [p[1] for rp in row_peaks for p in rp]
                pmax = max(allp) if allp else -400.0
                ceil_ = pmax if self.db_mode == 'auto' else float(self.db_ceiling)
                step = float(self.db_step)
            floor_ = ceil_ - 10.0 * step
            silent = gmax < -150.0 and self.db_mode == 'auto'
            if silent:                                        # цифровая тишина: всё -- точки
                floor_ = float('inf')
            onsets, flux = self._onsets(flux_frames, floor_, sm.hop, sr, i0, n, nrows) if want_flux else ([], [])
            bpm = self._tempo(flux, sm.hop, sr, n) if self.tempo else None
        row_pitches = [self._pitches(rp, floor_) for rp in row_peaks]
        row_chroma = []
        for pl in row_pitches:
            ch = [0.0] * 12
            for (f, _d, e) in pl:
                if 65.0 <= f <= 4500.0:
                    ch[int(round(_txt_midi(f))) % 12] += e
            row_chroma.append(ch)
        onset_ms = [o[0] for o in onsets]
        onset_rows = self._onset_kinds(onsets, row_pitches, nrows)

        self._onsets_full = onsets
        text, meta = self._format(cells, row_pitches, row_chroma, row_e, ch_e, onset_rows, onset_ms, bpm,
                                  edges, semis, aligned, group, ceil_, floor_, step, sr, i0, i1, total,
                                  nrows, row_len, len(tracks), channel, tiers, h, limits)
        return text, meta

    @staticmethod
    def _rows(rows, row_ms, n, sr, h):
        if rows is not None and row_ms is not None:
            raise ArgumentError('give rows or row_ms, not both')
        if row_ms is not None:
            if not isinstance(row_ms, (int, float)) or isinstance(row_ms, bool) or not math.isfinite(row_ms) or row_ms <= 0:
                raise ArgumentError('row_ms must be a positive finite number')
            per = row_ms / 1000.0 * sr
            k = n / per if per > 0 else n
            rows = int(math.ceil(k - 1e-9)) if k < n else n
        elif rows is None:
            rows = 64
        if not isinstance(rows, int) or isinstance(rows, bool) or rows < 1:
            raise ArgumentError('rows must be int >= 1')
        h.fear_bits(rows, 24, 'vis.text.rows')
        h.fear_value(rows, 20000, 16, 'vis.text.rows')
        return min(rows, n)

    @staticmethod
    def _nearest(centers, c):
        lo, hi = 0, len(centers) - 1
        while lo < hi:
            m = (lo + hi) // 2
            if centers[m] < c:
                lo = m + 1
            else:
                hi = m
        if lo > 0 and abs(centers[lo - 1] - c) <= abs(centers[lo] - c):
            lo -= 1
        return lo

    def _mix(self, sel, m_lo, m_hi, i0, i1, nrows, n, h):
        """Моно-копия [m_lo, m_hi) и энергии строк: сведённая и по каналам (для баланса)."""
        ln = m_hi - m_lo
        h.charge(ln * 4, 'vis.text.mono')
        h.stress(ln * len(sel) * 4, 'vis.text.mix')
        mono = array.array('f', bytes(ln * 4))
        srcs = [_VisSource(t) for t in sel]
        power = len(srcs) > 1 and (i1 - i0) <= 30 * sel[0].sample_rate
        self._power_mix = power
        per = None
        if power:
            h.charge(ln * 4 * len(srcs), 'vis.text.mono')
            per = [array.array('f', bytes(ln * 4)) for _ in srcs]
        k = 1.0 / len(sel)
        CH = 65536
        for a in range(m_lo, m_hi, CH):
            b = min(m_hi, a + CH)
            acc = None
            for q, s in enumerate(srcs):
                v = s.values(a, b)
                if per is not None:
                    per[q][a - m_lo:b - m_lo] = array.array('f', v)
                acc = v if acc is None else list(map(operator.add, acc, v))
            if len(srcs) > 1:
                acc = [x * k for x in acc]
            mono[a - m_lo:b - m_lo] = array.array('f', acc)
        row_e = [0.0] * nrows
        ch_e = [[0.0] * nrows for _ in srcs] + [[0.0] * nrows] if len(srcs) == 2 else None
        for r in range(nrows):
            a = i0 + r * n // nrows
            b = i0 + (r + 1) * n // nrows
            for c in range(a, b, CH):
                d = min(b, c + CH)
                seg = mono[c - m_lo:d - m_lo]
                row_e[r] += sum(map(operator.mul, seg, seg))
                if ch_e is not None:
                    vs = [s.values(c, d) for s in srcs]
                    for q, v in enumerate(vs):
                        ch_e[q][r] += sum(map(operator.mul, v, v))
                    ch_e[2][r] += sum(map(operator.mul, vs[0], vs[1]))
            cnt = max(1, b - a)
            row_e[r] /= cnt
            if power and ch_e is not None:
                row_e[r] = (ch_e[0][r] + ch_e[1][r]) / 2.0 / cnt
            if ch_e is not None:
                ch_e[0][r] /= cnt
                ch_e[1][r] /= cnt
                ch_e[2][r] /= cnt
        return (per if per is not None else mono), row_e, ch_e

    @staticmethod
    def _frame(t, j, mono, m_lo, h):
        P = t.cache.get(j)
        if P is None:
            P = TextSpectrogram._spec(t, t.centers[j], mono, m_lo, h)
            t.cache[j] = P
        return P

    @staticmethod
    def _spec(t, center, mono, m_lo, h):
        h.stress(t.n * t.n.bit_length(), 'vis.text.fft')
        chans = mono if isinstance(mono, list) else [mono]
        a = center - t.n // 2 - m_lo
        b = a + t.n
        P = None
        e2 = None
        nm = t.norm / len(chans)
        for one in chans:
            lo = max(0, a)
            hi = min(len(one), b)
            if hi > lo:
                seg = one[lo:hi].tolist()
                if lo > a or hi < b:
                    seg = [0.0] * (lo - a) + seg + [0.0] * (b - hi)
            else:
                seg = [0.0] * t.n
            xw = list(map(operator.mul, seg, t.win))
            X = rfft(xw)
            Pc = [(z.real * z.real + z.imag * z.imag) * nm for z in X]
            P = Pc if P is None else list(map(operator.add, P, Pc))
            if t.gated:
                sq = list(map(operator.mul, xw, xw))
                e2 = sq if e2 is None else list(map(operator.add, e2, sq))
        if len(chans) > 1:
            h.stress((len(chans) - 1) * t.n * t.n.bit_length(), 'vis.text.fft')
        ce = [0.0] + list(itertools.accumulate(e2)) if t.gated else None
        return P, ce

    @staticmethod
    def _gate(t, center, ce, ra, rb):
        """Доля кадра, относящаяся к строке: энергия сигнала в пересечении окна со строкой против
        веса окна там же. Ровный звук -> 1; звук целиком вне строки -> 0 (не протекает в соседей)."""
        n = t.n
        s0 = center - n // 2
        k0 = min(n, max(0, ra - s0))
        k1 = min(n, max(0, rb - s0))
        if k1 <= k0 or ce[n] <= 0.0:
            return 0.0
        ew = (t.cum_w[k1] - t.cum_w[k0]) / t.cum_w[n]
        es = (ce[k1] - ce[k0]) / ce[n]
        g = es / ew if ew > 0 else 0.0
        return 1.0 if g > 1.0 else g

    @staticmethod
    def _peaks(acc, inv, t, sr, f_lo, f_hi, out):
        """Тональные пики среднего спектра среза: локальный максимум, выше флангов на 15 дБ."""
        bw = sr / t.n
        a = max(2, int(f_lo / bw))
        b = min(len(acc) - 2, int(math.ceil(f_hi / bw)))
        L = _TXT_MAINLOBE
        n = len(acc)
        for k in range(a, b):
            p = acc[k]
            if p <= acc[k - 1] or p < acc[k + 1] or p <= 0.0:
                continue
            lft = [acc[q] for q in range(k - 3 * L, k - L - L // 2) if q >= 0]
            rgt = [acc[q] for q in range(k + L + L // 2 + 1, k + 3 * L + 1) if q < n]
            sides = [sum(v) / len(v) for v in (lft, rgt) if v]
            fl = min(sides) if sides else 0.0           # одна сторона может лежать на соседнем тоне
            pd = _txt_db(p * inv)
            if pd - _txt_db(fl * inv) < 15.0:
                continue
            l, r = _txt_db(acc[k - 1] * inv), _txt_db(acc[k + 1] * inv)
            den = l - 2.0 * pd + r
            dlt = 0.5 * (l - r) / den if den < 0 else 0.0
            if dlt > 0.5:
                dlt = 0.5
            elif dlt < -0.5:
                dlt = -0.5
            f = (k + dlt) * bw
            if f <= 0:
                continue
            e = (acc[k - 1] + p + acc[k + 1]) * inv
            out.append((f, _txt_db(e), e))

    @staticmethod
    def _pitches(peaks, floor_):
        """Пики выше пола (и не тише самого громкого больше чем на 40 дБ) без обертонов: пик, кратный (2..10) более низкому, не громче его больше чем
        на 3 дБ и для k >= 5 продолжающий его ряд (есть обертон k-1 или k-2), -- обертон этой ноты. Одна нота -- одна запись (самая громкая). Громкие первыми."""
        allp = sorted((p for p in peaks if p[1] >= floor_), key=lambda p: p[0])

        def has(f):
            return any(abs(x[0] - f) < 0.03 * f for x in allp)
        keep = []
        for p in allp:
            harm = False
            for q in keep:
                k = p[0] / q[0]
                kk = int(round(k))
                # высокий обертон (k >= 5) -- только если рядом есть и соседние обертоны той же ноты
                if 2 <= kk <= 10 and abs(k - kk) < 0.03 * kk and p[1] <= q[1] + 3.0 \
                        and (kk <= 4 or has(q[0] * (kk - 1)) or has(q[0] * (kk - 2))):
                    harm = True
                    break
            if not harm:
                keep.append(p)
        best = {}
        for p in keep:
            nm = _txt_note_name(_txt_midi(p[0]))
            if nm not in best or p[1] > best[nm][1]:
                best[nm] = p
        out = sorted(best.values(), key=lambda p: -p[1])
        # тон на 40 дБ тише самого громкого в срезе -- след боковых лепестков окна, не нота
        return [p for p in out if p[1] >= out[0][1] - 40.0] if out else out

    @staticmethod
    def _onset_kinds(onsets, row_pitches, nrows):
        """Строка -> '*' (новая нота), 'x' (удар/шум без новой ноты), '*x' (и то и другое)."""
        out = {}
        for (_ms, r, wide) in onsets:
            prev = {_txt_note_name(_txt_midi(f)): d for (f, d, _e) in row_pitches[r - 1]} if r > 0 else {}
            new = False
            for rr in (r, r + 1):
                if rr >= nrows:
                    continue
                for (f, d, _e) in row_pitches[rr][:4]:
                    nm = _txt_note_name(_txt_midi(f))
                    if nm not in prev or d >= prev[nm] + 3.0:
                        new = True
            kind = ('*x' if wide >= 6 else '*') if new else 'x'
            old = out.get(r, '')
            if '*' in old and 'x' not in kind:
                continue
            out[r] = kind if not old else ''.join(sorted(set(old + kind), key='*x'.index))
        return out

    def _onsets(self, frames, floor_, hop, sr, i0, n, nrows):
        """Атаки по положительному спектральному потоку грубых полос. -> ([(мс, строка, ширина)], поток)."""
        if len(frames) < 3:
            return [], []
        frames.sort(key=lambda x: x[0])
        prev = None
        flux = []
        for (_c, v) in frames:
            # порог -- от самой громкой полосы кадра: вход звука в полосу на уровне боковых
            # лепестков (свип, глиссандо) не считается ростом
            thr = max(floor_, max(v) - 40.0)
            if prev is None:
                flux.append(0.0)
            else:
                flux.append(sum(max(x, thr) - max(y, thr) for x, y in zip(v, prev) if x > y and x > thr))
            prev = v
        fps = sr / hop
        W = max(2, int(0.4 * fps))
        M = max(1, int(0.04 * fps))
        gap = max(1, int(0.08 * fps))
        R = max(2, int(0.06 * fps))
        res = []
        last = -gap
        F = len(flux)
        pref = [0.0]
        for x in flux:
            pref.append(pref[-1] + x)
        for i in range(1, F):
            x = flux[i]
            if x < 6.0:
                continue
            a, b = max(0, i - M), min(F, i + M + 1)
            if x < max(flux[a:b]):
                continue
            a, b = max(0, i - W), min(F, i + W + 1)
            mean = (pref[b] - pref[a]) / (b - a)
            if x < 1.5 * mean + 3.0 or i - last < gap:
                continue
            short = sum(flux[max(0, i - 1):i + 2])
            long_ = sum(flux[max(0, i - 1):i + 2 + R])
            if short < 0.6 * long_:                        # рост тянется дальше (свип, глиссандо) -- не атака
                continue
            last = i
            c = frames[i][0] + hop // 2                      # пик потока -- чуть раньше самой атаки
            v0 = frames[i - 1][1]
            v1 = frames[min(F - 1, i + 1)][1]
            wide = sum(1 for x, y in zip(v1, v0) if x > y + 3.0 and x > floor_)   # во скольких полосах рост
            res.append(((c - i0) * 1000.0 / sr, min(nrows - 1, max(0, (c - i0) * nrows // n)), wide))
        return res, flux

    @staticmethod
    def _tempo(flux, hop, sr, n):
        fps = sr / hop
        if not flux or fps < 40 or n / sr < 5.0:
            return None
        m = sum(flux) / len(flux)
        x = [v - m for v in flux]
        e0 = sum(v * v for v in x)
        if e0 <= 0:
            return None
        lo = max(1, int(fps * 60.0 / 200.0))
        hi = min(len(x) - 1, int(math.ceil(fps * 60.0 / 50.0)))
        if hi <= lo + 1:
            return None
        ac = {}
        for L in range(lo - 1, hi + 2):
            if 0 < L < len(x):
                ac[L] = sum(map(operator.mul, x[:-L], x[L:])) / e0
        def refine(L):
            a, b, c = ac.get(L - 1, ac[L]), ac[L], ac.get(L + 1, ac[L])
            den = a - 2 * b + c
            d = 0.5 * (a - c) / den if den < 0 else 0.0
            return 60.0 * fps / (L + max(-0.5, min(0.5, d)))
        peaks = [L for L in range(lo, hi + 1) if L in ac and ac[L] >= ac.get(L - 1, -9) and ac[L] >= ac.get(L + 1, -9)]
        if not peaks:
            return None
        def score(L):
            bpm = 60.0 * fps / L
            return ac[L] * math.exp(-0.5 * math.log2(bpm / 120.0) ** 2)
        peaks.sort(key=score, reverse=True)
        bl = peaks[0]
        if ac[bl] < 0.25:
            return None
        first = refine(bl)
        alt = None
        for L in peaks[1:]:                               # соперник не в октаву: 2/3, 3/2 и т. п.
            if ac[L] < 0.85 * ac[bl]:
                continue
            q = refine(L) / first
            if min(abs(q - 2.0), abs(q - 0.5), abs(q - 1.0)) < 0.08 * max(q, 1.0):
                continue
            alt = refine(L)
            break
        return (first, alt)

    # ------------------------------------------------------------------ текст
    def _mus(self):
        return self.musical or self.mode == 'chroma'

    def _pfmt(self):
        return self.peak_format or ('note' if self._mus() else 'hz')

    def _peak_label(self, f):
        if self._pfmt() == 'hz':
            return '%d' % int(round(f))
        nm = _txt_note_name(_txt_midi(f))
        return nm if self._pfmt() == 'note' else '%s:%d' % (nm, int(round(f)))

    @staticmethod
    def _digit(d, floor_, step):
        if d < floor_:
            return '.'
        k = int((d - floor_) / step)
        return str(9 if k > 9 else k)

    def _format(self, cells, row_pitches, row_chroma, row_e, ch_e, onset_rows, onset_ms, bpm, edges, semis,
                aligned, group, ceil_, floor_, step, sr, i0, i1, total, nrows, row_len, nch, channel, tiers, h,
                limits=DEFAULT):
        spec = self.mode == 'spectrum'
        ncols = len(edges) - 1 if spec else 12
        h.charge(nrows * (ncols * 2 + 96 + 12 * self.peaks), 'vis.text.out')
        h.stress(nrows * (ncols + 16), 'vis.text.format')
        L = []
        from ..analysis.common import _an_origin
        sel_v, v0, v1 = self._view
        origin = _an_origin(sel_v) / 1000.0
        t0 = origin + i0 / sr
        source_ms = sel_v.extra.get('source_duration_ms', total * 1000.0 / sr)
        total_label = _txt_time(source_ms / 1000.0) if source_ms is not None else 'unknown length'
        dur = (i1 - i0) / sr
        silent = floor_ == float('inf')
        title = self.title if self.title is not None else _TXT_TITLES[self.mode]
        if title:
            L.extend(title.splitlines())
        if sel_v.extra.get('time_basis') == 'edited':
            L.append('# Time is measured on the edited audio timeline.')
        if channel >= 0:
            chs = 'channel %d of %d' % (channel, nch)
        elif nch > 1:
            chs = ('%d channels, power averaged' % nch) if getattr(self, '_power_mix', False) \
                else '%d channels mixed to mono' % nch
        else:
            chs = 'mono'
        show_bal = self.balance and ch_e is not None and channel < 0
        show_w = ch_e is not None and channel < 0 and (self.width is None or self.width)
        if self._prof == 'short':
            L.append('# profile: short sound (fine time rows, small FFT window)')
        if self.verbose:
            L.append('# microaudio text %s: each line below the header is one slice of time'
                     % ('spectrogram' if spec else 'chromagram'))
            L.append('# audio: %s-%s of %s, %d Hz, %s' % (_txt_time(t0), _txt_time(t0 + dur), total_label, sr, chs))
            L.append('# rows: %d, each %.3f s; the time label is the start of the slice' % (nrows, row_len / sr))
            if spec:
                L.append("# cells: energy of a frequency band (strongest moment within the slice). "
                         "9 = within %g dB of the ceiling, each step down = %g dB quieter, 0 = %g..%g dB below, "
                         "'.' = quieter than that" % (step, step, 9 * step, 10 * step))
                if silent:
                    L.append('# ceiling: none, the view is digital silence')
                else:
                    L.append('# ceiling: %.1f dB (%s; a full-scale sine = 0 dB)' %
                             (ceil_, 'loudest cell in this view' if self.db_mode == 'auto' else 'fixed'))
                L.extend(self._band_header(edges, semis, aligned if self._mus() else None, group))
            else:
                L.append("# cells: strength of each pitch class (all octaves folded together) relative to the "
                         "strongest pitch class in the same slice: 9 = strongest, each step down = %g dB weaker, "
                         "'.' = weaker than %g dB or no tone" % (self.chroma_step, 10 * self.chroma_step))
                L.append('# columns: C C# D D# E F F# G G# A A# B (in the ruler lowercase = sharp: c = C#)')
                L.append("# a slice whose tones are all quieter than %g dB below the loudest tone is shown as '.'"
                         % (10 * step))
        else:
            L.append('# %s-%s (of %s), %s; %d rows of %.3f s, time = start of the row'
                     % (_txt_time(t0), _txt_time(t0 + dur), total_label, chs, nrows, row_len / sr))
            if spec:
                if silent:
                    L.append('# the view is digital silence')
                else:
                    L.append('# each digit step = %g dB; 9 = loudest in this view; "." = more than %g dB below it'
                             % (step, 10 * step))
                L.extend(self._band_header(edges, semis, aligned if self._mus() else None, group, short=True))
            else:
                L.append('# columns: C C# D D# E F F# G G# A A# B (ruler: lowercase = sharp); each digit step = %g dB '
                         'below the strongest note of the row' % self.chroma_step)
        extra = []
        if self.loudness:
            extra.append('rms = loudness in dBFS' + (' (a full-scale sine = -3)' if self.verbose else ''))
        if show_bal:
            extra.append("bal = left/right balance (L3 = left louder by 3 dB, '=' = balanced)")
        if show_w:
            extra.append('corr = left/right correlation of the slice (1 = mono, 0 = wide, -1 = opposite polarity)')
        if self.peaks:
            fmt = {'note': 'note names, A4 = 440 Hz', 'hz': 'Hz', 'both': 'note:Hz, A4 = 440 Hz'}[self._pfmt()]
            lv = ', ":-6" = level in dB (full-scale sine = 0)' if self.tones_level else ''
            if self._mus():
                extra.append('tones = notes heard (%s%s), loudest first, overtones removed' % (fmt, lv))
            else:
                extra.append('tones = strongest pitched components (%s%s), loudest first, overtones removed' % (fmt, lv))
        if self.onsets:
            extra.append("on: * = a new note starts, x = a drum hit or noise burst" if self._mus()
                         else "on: * = a new tone starts, x = a hit, click or noise burst")
        if extra:
            L.append('# right side: ' + '; '.join(extra))
        dur_v = (v1 - v0) / 1000.0
        if self.loudness_line or (self.loudness_line is None and dur_v <= 30.0):
            from ..analysis.loudness import loudness
            lu = loudness(sel_v, start_ms=v0, end_ms=v1, limits=limits, state=h)
            if lu['whole_lufs'] is not None:
                L.append('# loudness: %.1f LUFS (whole view), true peak %.1f dBTP' % (lu['whole_lufs'], lu['true_peak_dbtp']))
        if show_w and dur_v <= 30.0:
            from ..analysis.stereo import stereo_stats
            ws = stereo_stats(sel_v, start_ms=v0, end_ms=v1, limits=limits, state=h)['warnings']
            if ws:
                L.append('# STEREO WARNINGS: ' + '; '.join(ws))
        if self.tempo:
            if self._mus():
                if bpm:
                    tx = 'about %d BPM' % int(round(bpm[0]))
                    if bpm[1]:
                        tx += ' (or %d BPM)' % int(round(bpm[1]))
                    if self.verbose:
                        tx += ', estimated from onsets'
                else:
                    tx = 'no steady beat found'
                L.append('# tempo: ' + tx)
            elif bpm:
                tx = 'about %d per minute' % int(round(bpm[0]))
                if bpm[1]:
                    tx += ' (or %d per minute)' % int(round(bpm[1]))
                L.append('# steady pulse of onsets: ' + tx)
            else:
                L.append('# steady pulse of onsets: none')
        tnd = 3 if row_len / sr < 0.01 else 2
        tw = len(_txt_time(origin + i1 / sr, tnd))
        # линейка
        if spec:
            gs = group if group and group < ncols else 0
            parts = []
            c = 0
            while c < ncols:
                k = gs or ncols
                k = min(k, ncols - c)
                width = 2 * k - 1
                lab = self._group_label(edges, c, aligned if self._mus() else None, semis) if gs \
                    else self._plain_ruler(edges, c, k)
                parts.append(lab[:width].ljust(width))
                c += k
            grid_head = ' | '.join(parts)
        else:
            gs = 0
            grid_head = ' '.join(_TXT_CHROMA_RULER)
        tail_names = []
        if self.loudness:
            tail_names.append(('rms', 4))
        if show_bal:
            tail_names.append(('bal', 3))
        if show_w:
            tail_names.append(('corr', 4))
        if self.peaks:
            pw = max(5, self.peaks * ((5 if self._pfmt() != 'both' else 10) + (4 if self.tones_level else 0)))
            tail_names.append(('tones', pw))
        if self.onsets:
            tail_names.append(('on', 2))
        if self.fence:
            L.append('```text')
        line = 'time'.ljust(tw) + ' | ' + grid_head
        if tail_names:
            line += ' || ' + ' | '.join(nm.ljust(w) for nm, w in tail_names)
        L.append(line.rstrip())
        meta_rows = []
        for r in range(nrows):
            ts = t0 + r * row_len / sr
            pl = row_pitches[r]
            if spec:
                digs = [self._digit(d, floor_, step) for d in cells[r]]
            else:
                ch = row_chroma[r]
                cm = max(ch)
                if cm <= 0 or not pl:
                    digs = ['.'] * 12
                else:
                    top = _txt_db(cm)
                    digs = [self._digit(_txt_db(v), top - 10 * self.chroma_step, self.chroma_step) for v in ch]
            if gs:
                grid = ' | '.join(' '.join(digs[c:c + gs]) for c in range(0, len(digs), gs))
            else:
                grid = ' '.join(digs)
            names = [((self._peak_label(f) + (':%d' % round(d) if self.tones_level else '')), f, d)
                     for (f, d, _e) in pl[:self.peaks]]
            rms = _txt_db(row_e[r]) if row_e[r] > 0 else -400.0
            bal = None
            if show_bal:
                el, er = ch_e[0][r], ch_e[1][r]
                if el <= 1e-14 and er <= 1e-14:
                    bal = '.'
                else:
                    dd = _txt_db(el) - _txt_db(er)
                    dd = max(-40.0, min(40.0, dd))
                    bal = '=' if abs(dd) < 1.0 else ('L%d' % int(round(dd)) if dd > 0 else 'R%d' % int(round(-dd)))
            on = onset_rows.get(r, '')
            tails = []
            for nm, w in tail_names:
                if nm == 'rms':
                    v = '%d' % int(round(rms)) if rms > -120 else '-inf'
                elif nm == 'bal':
                    v = bal
                elif nm == 'corr':
                    el, er, ex = ch_e[0][r], ch_e[1][r], ch_e[2][r]
                    v = ('%+.1f' % max(-1.0, min(1.0, ex / math.sqrt(el * er)))) if el > 1e-14 and er > 1e-14 else '.'
                elif nm == 'tones':
                    v = ' '.join(x[0] for x in names) or '-'
                else:
                    v = on
                tails.append(v.ljust(w))
            line = _txt_time(ts, tnd).rjust(tw) + ' | ' + grid
            if tails:
                line += ' || ' + ' | '.join(tails)
            L.append(line.rstrip())
            meta_rows.append({'start_ms': ts * 1000.0, 'cells': ''.join(digs), 'rms_db': rms, 'balance': bal,
                              'tones': [{'freq': f, 'note': _txt_note_name(_txt_midi(f)), 'db': d} for (f, d, _e) in pl],
                              'onset': on})
        if self.fence:
            L.append('```')
        if self.onset_list and self.onsets:
            kinds = []
            for (ms, r, _w) in self._onsets_full:
                kinds.append('%.1f%s' % (t0 * 1000.0 + ms, onset_rows.get(r, '') or '*'))
            L.append('Onsets (ms): ' + (', '.join(kinds) if kinds else 'none'))
        if self.pitch_events:
            from ..analysis.pitch import pitch_events, _pe_line
            pe = pitch_events(sel_v, start_ms=v0, end_ms=v1, limits=limits, state=h)
            evs = [e for e in pe['events'] if e['kind'] in ('step', 'glide', 'mod')]
            L.append('Pitch events (ms): ' + ('; '.join('%.1f %s' % (e['t_ms'], _pe_line(e)) for e in evs) if evs else 'none'))
        notes = self._note_events(row_pitches, onset_rows, nrows, row_len, sr, i0)
        if self.notes_summary:
            if notes:
                if self._pfmt() == 'hz':
                    L.append('Tones heard (start time, frequency in Hz, length in seconds), in order:')
                    parts = ['%s %d %.2f' % (_txt_time(st), int(round(440.0 * 2.0 ** ((_txt_midi_name(nm) - 69) / 12.0))), ln)
                             for (st, nm, ln) in notes]
                else:
                    L.append('Notes heard (start time, note, length in seconds), in order:')
                    parts = ['%s %s %.2f' % (_txt_time(st), nm, ln) for (st, nm, ln) in notes]
                for k in range(0, len(parts), 8):
                    L.append('; '.join(parts[k:k + 8]))
            else:
                L.append('Notes heard: none.' if self._pfmt() != 'hz' else 'Tones heard: none.')
        footer = self.footer if self.footer is not None else _TXT_FOOTERS[self.mode]
        if footer:
            L.extend(footer.splitlines())
        text = '\n'.join(L) + '\n'
        meta = {'kind': 'text-' + self.mode, 'sample_rate': sr, 'start_ms': t0 * 1000.0,
                'end_ms': (t0 + dur) * 1000.0, 'rows': nrows, 'row_ms': row_len / sr * 1000.0,
                'band_edges': list(edges) if spec else None, 'group': gs,
                'db_ceiling': ceil_, 'db_floor': floor_, 'db_step': step,
                'fft_sizes': [t.n for t in tiers], 'tempo_bpm': bpm[0] if bpm else None,
                'tempo_alt_bpm': bpm[1] if bpm else None, 'onsets_ms': onset_ms,
                'notes': [{'start_s': st, 'note': nm, 'length_s': ln} for (st, nm, ln) in notes], 'lines': meta_rows,
                'cells_db': [list(rw) for rw in cells], 'profile': self._prof}
        return text, meta

    def _note_events(self, row_pitches, onset_rows, nrows, row_len, sr, i0):
        """Ноты как события: нота звучит, пока есть в строках; новая атака той же ноты ('*' в строке и
        рост на 3 дБ в ней или следующей) -- новое событие. Одиночный слабый проблеск (одна строка и на
        12 дБ тише самой громкой ноты строки) -- не нота. -> [(начало с, нота, длительность с)]."""
        k = max(self.peaks, 4)

        def level(r):
            if r >= nrows:
                return {}
            return {_txt_note_name(_txt_midi(f)): d for (f, d, _e) in row_pitches[r][:k]}
        active = {}                                      # нота -> [начало, последний уровень, пик, громкость строки]
        out = []

        def close(nm, r):
            st, _last, pk, top = active.pop(nm)
            if r - st >= 2 or pk >= top - 12.0:
                out.append((st, nm, r))
        nxt = level(0)
        for r in range(nrows + 1):
            cur, nxt = nxt, level(r + 1)
            attack = '*' in onset_rows.get(r, '')
            for nm in list(active):
                if nm not in cur or (attack and max(cur[nm], nxt.get(nm, -400.0)) >= active[nm][1] + 3.0):
                    close(nm, r)
            top = max(cur.values()) if cur else -400.0
            for nm, d in cur.items():
                if nm in active:
                    active[nm][1] = d
                    active[nm][2] = max(active[nm][2], d)
                else:
                    active[nm] = [r, d, d, top]
        out.sort(key=lambda e: (e[0], -_txt_midi_name(e[1])))
        return [((i0 + st * row_len) / sr, nm, (en - st) * row_len / sr) for (st, nm, en) in out]

    @staticmethod
    def _fmt_hz(f):
        if f >= 1000:
            s = '%.1fk' % (f / 1000.0)
            return s.replace('.0k', 'k')
        return '%d' % int(round(f))

    def _group_label(self, edges, c, aligned, semis):
        if aligned is not None:
            return _txt_note_name(aligned + c * round(semis))
        return self._fmt_hz(edges[c])

    def _plain_ruler(self, edges, c, k):
        """Без групп: метки частот над столбцами, где влезают."""
        width = 2 * k - 1
        buf = [' '] * width
        pos = 0
        while pos < k:
            lab = self._fmt_hz(edges[c + pos])
            x = 2 * pos
            if x + len(lab) <= width:
                buf[x:x + len(lab)] = list(lab)
                pos += (len(lab) + 2) // 2 + 1
            else:
                break
        return ''.join(buf)

    def _band_header(self, edges, semis, aligned, group, short=False):
        n = len(edges) - 1
        out = []
        if short:
            si = int(round(semis))
            if aligned is not None and group and group * si == 12 and aligned % 12 == 0:
                names = []
                for k in range(group):
                    a = _TXT_NOTES[(k * si) % 12]
                    b = _TXT_NOTES[(k * si + si - 1) % 12]
                    names.append(a if si == 1 else '%s-%s' % (a, b))
                out.append('# columns: low to high; groups between "|" are octaves (ruler shows the octave\'s C, '
                           'C4 = middle C); inside an octave: %s' % ', '.join(names))
            elif group and abs(semis * group - 12.0) < 0.01:
                out.append('# columns: %d frequency bands, low to high, %d per octave; groups between "|" are '
                           'octaves (frequency doubles), the ruler shows the lowest frequency of each group in Hz'
                           % (n, group))
            else:
                out.append('# columns: %d bands, low to high; low edges in Hz: %s'
                           % (n, ' '.join(self._fmt_hz(f) for f in edges[:-1])))
            return out
        if aligned is not None:
            si = int(round(semis))
            if si == 1:
                inner = 'one note each'
            else:
                inner = '%d semitones each' % si
            if group and group * si == 12 and aligned % 12 == 0:
                names = []
                for k in range(group):
                    a = _TXT_NOTES[(k * si) % 12]
                    b = _TXT_NOTES[(k * si + si - 1) % 12]
                    names.append(a if si == 1 else '%s-%s' % (a, b))
                out.append('# columns: %d frequency bands (%s), low to high; groups between "|" are octaves, '
                           'labelled by the octave\'s C in the ruler (C4 = middle C = 261.6 Hz); '
                           'inside an octave the columns are %s' % (n, inner, ', '.join(names)))
            else:
                out.append('# columns: %d frequency bands (%s), low to high, starting at %s'
                           % (n, inner, _txt_note_name(aligned)))
        else:
            out.append('# columns: %d frequency bands, low to high, logarithmic spacing%s'
                       % (n, (', %d bands per group between "|"' % group) if group else ''))
        out.append('# band low edges, Hz: ' + ' '.join(self._fmt_hz(f) for f in edges[:-1]) +
                   '; top edge ' + self._fmt_hz(edges[-1]))
        return out
