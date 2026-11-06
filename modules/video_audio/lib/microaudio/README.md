<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microaudio

Аудиобиблиотека на чистом Python, только stdlib. Принимает недоверенные медиа: битый или враждебный вход
даёт исключение либы, а не зависание, взрыв памяти или голый `IndexError`.

## Что умеет

| Область | Функции |
|---|---|
| Декод файла | `decode(src)`, `probe(src)`, `sniff(src)`: WAV, FLAC, MP3 (MPEG-1/2/2.5 Layer III), AAC в ADTS (LC, HE-AAC v1, HE-AAC v2), Opus в Ogg; `src` — байты, объект источника или путь |
| Файл кусками | `open_file(src, block_samples=)`: источник окнами, блоки PCM, перемотка `seek(ms \| sample=)` (см. ниже) |
| Потоковый вход | `open_stream(codec, config)`, `probe_stream(...)`: пакеты контейнера (mp4/mkv) для AAC, MP3, FLAC, PCM, Opus; `out=buf` без выделений; перемотка `reset(packet_index)` с признаком `settled` |
| Асинхронный вход | `open_stream_async(...)`: тот же декодер в отдельном процессе (через дверь хоста) |
| Кодирование | `encode(sound, 'wav' \| 'mp3', options)`; кусками — `open_encoder(...)`, `encode_iter(blocks, ...)` |
| Монтаж | `envelope`, `fade_in`, `fade_out`, `crossfade`, `cut`, `delete`, `concat`, `repeat`, `pad`, `mix(..., position=)`, кривые `Envelope.*` |
| Уровни и анализ | `rms_db`, `peak_db`, `find_segments`, `silence_segments`, `total_silence_ms`, `strip_threshold`, `spectrum`, `dominant_freq`, `goertzel`, `detect_dtmf`, `band_amplitude_db` |
| Децибелы | `amplitude_to_db`, `db_to_amplitude`, `power_to_db`, `db_to_power`, `full_scale`, `sample_to_dbfs`, `dbfs_to_sample` |
| DSP | `gain`, `gain_db`, `add`, `sub`, `mul`, `blend`, `invert_value`, `reverse_time`, `limiter`, `remix_channels`, `resample`, `biquad`, `equalizer`, `graphic_eq`, `synth`, `make_track`, `fill_track`, `fft`, `ifft`, `rfft`, `irfft` |
| Визуализация | `WaveformVisualizer`, `SpectreVisualizer`: рисуют в буфер BGRA (8/16/32 бит на канал) и отдают метаданные шкал |
| Звук текстом | `TextSpectrogram`: спектрограмма или хромаграмма текстом для модели без зрения (см. ниже) |
| Анализ коротких звуков | `stereo_stats`, `level_curve`, `envelope_shape`, `TextEnvelope`, `pitch_track`, `pitch_events`, `loudness`, `partials`, `compare`, `summarize` (см. ниже) |

`probe(src)` для всех форматов возвращает `AudioInfo`: `format` (`wav`, `flac`, `mp3`, `aac`, `ogg`), `subtype`
(`wav-pcm`, `mp3-cbr`, `aac-lc`, `opus`, ...), `track_count`, `sample_rate`, `sample_format`, `duration_ms`,
`declared_samples`, `native_output_bytes` (сколько байт отсчётов даст `decode`), `trailing_bytes`; у Opus ещё
`pre_skip` и `input_sample_rate` (у прочих — 0).

Данные: `Track` — один канал (`samples: bytearray`, `sample_rate`, `sample_format`, `channel_role`),
`Sound` — набор дорожек. Форматы отсчётов: `u8`, `s16`, `s24`, `s32`, `f32`, `f64`.
Функции не меняют входные дорожки и возвращают новые.

## Звук текстом

`TextSpectrogram().render(audio, rows=None, row_ms=None, start_ms=None, end_ms=None, channel=-1)` →
`(text, meta)`. Первая строка — заголовок по-английски, что это и как читать, последняя — «End of spectrogram.» (свойства `title` / `footer`: `None` — стандартные, `''` — убрать, или свой текст). Строка — срез времени с меткой, столбец — полоса частот, цифра — уровень: `9` — в пределах
шага от потолка, каждая ступень ниже — ещё шаг (по умолчанию 6 дБ), `.` — тише. Ячейки через пробел, группы
через `|`: так цифры не склеиваются в токены и столбцы не съезжают. Шапка описывает формат словами, так что
файл понятен модели без инструкций.

- Полосы по умолчанию — 32 полосы по 3 полутона от C2 до C10, группы — октавы; можно задать свою ось
  (`min_freq`, `max_freq`, `columns`, `group`).
- Длинное окно FFT для низов, короткое для верхов; длинное окно не длиннее ~2.5 строк, а доля кадра,
  попавшая в строку, взвешивается по энергии сигнала — звук не «протекает» в соседние строки.
- Справа от сетки: громкость среза, баланс L/R (для стерео), сильнейшие тональные пики нотами
  (`peak_format`: ноты, Гц или оба), отметка атаки; в шапке — оценка темпа (с альтернативой, если она
  почти равноправна). Каждую подпорку можно выключить.
- По умолчанию всё в герцах, без нот (`musical = False`): названия нот наводят модель на мысль, что это
  обязательно музыка, а там может быть речь или любой звук. Заголовок прямо говорит: это может быть
  музыка, речь, другие звуки или смесь. `musical = True` — линейка октав от C, тоны и сводка нотами,
  темп в BPM.
- Шапка по умолчанию короткая (5–6 строк); `verbose = True` — полная, с границами полос и потолком в дБ.
  Линейка и сетка по умолчанию стоят внутри блока ```` ```text ```` (`fence = False` — без него).
- В столбце тонов обертоны сняты: одна нота пианино даёт одну ноту, а не «аккорд» из гармоник.
  Атаки двух видов: `*` — новая нота, `x` — удар или шум без новой ноты.
- `notes_summary = True` — под сеткой список нот (начало, нота, длительность): готовая транскрипция.
- `mode = 'chroma'` — 12 столбцов C..B (октавы сложены), уровни относительно сильнейшего класса в срезе.
- `meta` — то же структурой: границы полос, потолок и пол в дБ, атаки в мс, темп, по строкам — ячейки,
  громкость, баланс, тоны с частотами.
- `profile`: `'auto'` (по умолчанию), `'music'`, `'short'`. Авто включает короткий профиль на виде короче
  500 мс, если не заданы `rows` / `row_ms`: окно FFT ~10 мс, строки по 2 мс (до 150 мс звука; дальше
  75–150 строк), шаг 7 дБ, без темпа, со списком атак. Шапка называет профиль.
- `tones_level = True` — тон с уровнем: `1760:-3` (дБ, синус полной шкалы = 0).
- `onset_list` (`None` — включён в коротком профиле) — под сеткой `Onsets (ms): 1.3*x, ...`.
- `bands_per_octave` (1–48) — плотность полос вместо `columns`: 24 разводят 1065 и 1145 Гц.
- `width` (`None` — для стерео включён) — колонка `corr`, корреляция L/R среза (1 — моно, 0 — широко,
  −1 — противофаза). Для вида до 30 с в шапке строка громкости (`loudness_line`) и строка
  `# STEREO WARNINGS:`, если `stereo_stats` что-то нашёл; каналы в сетке складываются по мощности, так что
  противофаза не пропадает.
- `pitch_events = True` — под сеткой `Pitch events (ms):` — ступеньки, глиссандо, модуляция.

## Анализ коротких звуков

Функции для звуков в десятки и сотни миллисекунд (уведомления, клики, сигналы интерфейса): что звучит,
как начинается и кончается, как гуляет высота, насколько громко, из каких линий сделано, чем отличается
от другого звука. Все принимают `Sound`, `Track` или список дорожек, окно `start_ms` / `end_ms`, `limits`
и `state`. Возвращают `Report` — `dict` с данными (единицы в именах ключей: `_ms`, `_hz`, `_db`, `_lufs`) и
методом `text()`: тот же отчёт текстом для модели (заголовок по-английски, шапка `# ...`, данные в
```` ```text ````, концовка `End of <kind>.`). Догадки (`guess`, `verdict`) всегда идут рядом с `basis` —
на каких числах они основаны. Уровни в дБFS: синус полной шкалы = −3 дБ по мощности (`level_curve`) или
0 дБ по амплитуде (линии, тоны).

| Функция | Что даёт |
|---|---|
| `stereo_stats(sound, bands=None, pair=(0, 1))` | По октавам (или своим полосам) и итогом: энергия, `corr`, `side_mid_db`, `mono_loss_db`, `balance_db`; `warnings` — противофаза в громкой полосе, потеря при сведении в моно больше 6 дБ, молчащий канал |
| `level_curve(audio, hop_ms=1, window_ms=2·hop, band=None, channel=-1)` | Уровень по времени: `db[]` с шагом `hop_ms`, `peak_db`, `peak_ms`; `band=(lo, hi)` — только эта полоса (фильтр нулевой фазы) |
| `envelope_shape(audio, band=None, channel=-1)` | Атака (−40 → −3 дБ), полка (в пределах 6 дБ от пика; провалы до 2 мс прощаются), рябь и наклон полки, спад (первые 20 мс и поздний), срез (≥ 10 дБ за ≤ 10 мс), хвост до −60 дБ, пульсации (`gate_rate_hz`, `duty`); `guess`: `pulse-train`, `sustain`, `swell`, `gate-hold`, `hit-decay`, `other` |
| `TextEnvelope().render(audio)` | `(text, meta)`: огибающая строками по `hop_ms` (1 мс, не больше `max_rows` = 400 строк) с полосой `#` по 3 дБ и метками атаки, пика, конца полки, среза |
| `pitch_track(audio, hop_ms=1, min_hz=50, max_hz=20000, partials=1, floor_db=-50)` | Точная мгновенная частота сильнейших линий: `lines[{id, hz[], db[]}]`, `None` — линии нет |
| `pitch_events(audio_or_track, ...)` | События: `step` (скачок с плато по обе стороны, переход ≤ 2 мс), `glide` (≥ 1 полутона, `curve` `lin` / `exp`), `mod` (`rate_hz`, `depth_hz`, `center_hz`: вибрато или FM), `on` / `off`. Принимает звук или готовый `pitch_track` |
| `loudness(audio)` | ITU-R BS.1770 / EBU R128: `integrated_lufs` (с гейтами; `None` короче 400 мс), `whole_lufs` (весь звук без гейтов — для коротких), `momentary_max_lufs`, `short_term_max_lufs` (`None` короче 3 с), `true_peak_dbtp` (×4), `sample_peak_dbfs`, `per_channel[]` |
| `partials(audio, max_lines=24, floor_db=-50, channel=-1)` | Линии спектра: `hz`, `db` (средний), `peak_db`, начало, конец, спад до −20 дБ, номер гармоники; `f0_hz`, `inharmonicity`, `tonal_fraction`, `sidebands[]` (центр, шаг, порядки, оценка индекса, `guess` FM / AM), `ring_pairs[]`, `subharmonic`, `lines_outlive_f0`, `noise_band_hz`; `verdict`: `pure tone`, `harmonic/buzzy`, `inharmonic/bell-like`, `FM tone`, `ring-modulated`, `tone with sub-octave`, `noise band`, `mixed` |
| `compare(a, b, align='onset')` | Два звука, выровненные по первой атаке (`'start'` или сдвиг в мс): `shift_ms`, таблица `measures` (a, b, a − b) и разностная спектрограмма `grid`: `0` — в пределах 3 дБ, `a` / `b` — громче на 3–9 дБ, `A` / `B` — больше 9 дБ, `.` — оба тихие. `a` и `b` — звуки или источники |
| `summarize(items, names=None)` | Строка на звук: длительность, пики, LUFS, центроид, `corr`, форма огибающей, атака, полка, f0, вердикт, предупреждения; `captions[]` — подписи для сетки картинок хоста |

```python
import microaudio as ma
snd = ma.decode(open('notify.wav', 'rb').read())
print(ma.envelope_shape(snd).text())          # gate-hold, атака 1.5 мс, полка 45 мс, срез
print(ma.pitch_events(snd).text())            # ступеньки 1760 -> 1244 -> 932 Гц
print(ma.partials(snd)['verdict'])            # 'FM tone'
print(ma.compare(snd, ma.decode(other)).text())
```

Скорость (стерео 48 кГц, 300 мс звука, одно ядро): каждая функция — до 0.3 с, `TextSpectrogram` — ~0.4 с,
`compare` (полное описание обоих звуков) — ~2 с.

### Примеры текста

Сигналы — из тестов (`tests/test_microaudio.py`, раздел анализа коротких звуков); длинные таблицы обрезаны
(`...`).

`stereo_stats(s3)` — S3: тон 1 кГц, R = −L:

````text
Stereo image of a sound, per frequency band. corr = correlation of left and right (1 = same signal, 0 = independent, -1 = opposite polarity); side/mid = how much of the sound is in the difference L-R; mono loss = how much quieter the sound gets when L and R are summed to mono.
# 0.0-200.0 ms, 48000 Hz, channels 0 and 1
# whole sound: corr -1.00, side/mid 60.0 dB, mono loss -60.0 dB, balance +0.0 dB (L louder if +)
# WARNINGS: antiphase in 500-1000 Hz: corr -1.00; antiphase in 1000-2000 Hz: corr -1.00; mono fold-down loses 60.0 dB
```text
band Hz      | energy dB | corr  | side/mid dB | mono loss dB | balance dB
31-62        |    -105.4 | -1.00 |        60.0 |        -60.0 |       +0.0
62-125       |    -100.0 | -1.00 |        60.0 |        -60.0 |       +0.0
125-250      |     -95.7 | -1.00 |        60.0 |        -60.0 |       +0.0
250-500      |     -84.7 | -1.00 |        60.0 |        -60.0 |       +0.0
500-1000     |      -2.2 | -1.00 |        60.0 |        -60.0 |       +0.0
1000-2000    |       0.0 | -1.00 |        60.0 |        -60.0 |       +0.0
2000-4000    |     -99.5 | -1.00 |        60.0 |        -60.0 |       +0.0
4000-8000    |    -123.0 | -1.00 |        60.0 |        -56.9 |       +0.0
8000-16000   |    -140.7 | -1.00 |        60.0 |        -39.2 |       +0.0
16000-24000  |    -153.4 | -1.00 |        60.0 |        -26.5 |       +0.0
```
End of stereo_stats.
````

`level_curve(e1, hop_ms=5)` — E1: гейт 1 кГц:

````text
Amplitude envelope of a sound: how its loudness rises and falls in time. Levels are in dB (0 = the loudest moment).
# 20 rows of 5.0 ms from 0.0 ms; dB relative to the peak (-7.2 dBFS); "." = more than 60 dB below
```text
time ms |   dB | level (# = 3 dB)
    0.0 |   -2 | ###################
    5.0 |   -1 | ####################
   10.0 |    0 | ####################
   15.0 |    0 | ####################
   20.0 |   -1 | ####################
   25.0 |   -2 | ###################
   30.0 |   -3 | ###################
   35.0 |   -4 | ###################
   40.0 |   -4 | ###################
   45.0 |   -4 | ###################
   50.0 |   -7 | ##################
...
```
End of level_curve.
````

`envelope_shape(e1)`:

````text
Amplitude envelope of a sound: how its loudness rises and falls in time. Levels are in dB (0 = the loudest moment).
# 100.0 ms from 0.0 ms
```text
attack 1.5 ms, hold 47.0 ms (ripple 5.7 dB, slope -0.10 dB/ms), cut 24.8 dB in 4.5 ms, decay -2.28 dB/ms, tail 23.5 ms
guess: gate-hold -- hold 47.0 ms (slope -0.10 dB/ms, ripple 5.7 dB), then cut 24.8 dB in 4.5 ms
```
End of envelope_shape.
````

`TextEnvelope().render(e1)[0]`:

````text
Amplitude envelope of a sound: how its loudness rises and falls in time. Levels are in dB (0 = the loudest moment).
# 100 rows of 1.0 ms from 0.0 ms; dB relative to the peak (-7.0 dBFS); "." = more than 60 dB below
# attack 1.5 ms, hold 47.0 ms (ripple 5.7 dB, slope -0.10 dB/ms), cut 24.8 dB in 4.5 ms, decay -2.28 dB/ms, tail 23.5 ms
# guess: gate-hold -- hold 47.0 ms (slope -0.10 dB/ms, ripple 5.7 dB), then cut 24.8 dB in 4.5 ms
```text
time ms |   dB | level (# = 3 dB)
    0.0 |  -10 | #################    <- attack starts
    1.0 |   -3 | ###################  <- attack ends (-3 dB)
    2.0 |   -1 | ####################
    3.0 |   -1 | ####################
    4.0 |   -1 | ####################
    5.0 |   -1 | ####################
    6.0 |   -1 | ####################
    7.0 |    0 | ####################
    8.0 |    0 | ####################
    9.0 |    0 | ####################
   10.0 |    0 | ####################
...
```
End of envelope.
````

`pitch_track(p1)` — P1: ступеньки 1760 → 1244 → 932 → 659 Гц:

````text
Pitch track of a sound: the exact frequency of its strongest tonal line over time. "-" = the line is silent at that moment.
# 244 rows of 1.0 ms; frequency in Hz : level in dB (full-scale sine = 0)
```text
time ms | line 0
    0.0 | 1742:-9
    1.0 | 1754:-6
    2.0 | 1762:-6
    3.0 | 1759:-6
    4.0 | 1760:-6
    5.0 | 1760:-6
    6.0 | 1760:-6
    7.0 | 1760:-6
    8.0 | 1760:-6
    9.0 | 1760:-6
   10.0 | 1760:-6
...
```
End of pitch_track.
````

`pitch_events(p1)`:

````text
Pitch events of a sound: steps (jumps in under 2 ms), glides (smooth slides), modulation (periodic wobble of the frequency: vibrato or FM) and where tonal lines start and stop.
# times in ms from the start of the sound; 1 tonal line(s) tracked
```text
time ms | line | event
    0.0 |    0 | tone starts at 1760 Hz
   61.0 |    0 | step 1760 -> 1244 Hz in 1.0 ms
  122.0 |    0 | step 1244 -> 932 Hz in 0.0 ms
  183.0 |    0 | step 932 -> 659 Hz in 0.0 ms
```
End of pitch_events.
````

`loudness(e1)`:

````text
Loudness of a sound by ITU-R BS.1770 / EBU R128: LUFS are loudness units relative to full scale; true peak includes peaks between samples.
# 100.0 ms, 48000 Hz, 1 channel(s)
```text
measure                 | value
whole sound, LUFS       | -12.0
integrated, LUFS        | - (sound shorter than 400 ms)
momentary max, LUFS     | -12.0
short-term max, LUFS    | - (sound shorter than 3 s)
true peak, dBTP         | -4.0
sample peak, dBFS       | -4.0
channel mono            | -12.0 LUFS, true peak -4.0 dBTP
```
End of loudness.
````

`partials(q3)` — Q3: FM, несущая 1065 Гц, модуляция 80 Гц, индекс 0.8:

````text
Spectral lines of a sound: what it is made of. Each tonal line with its level, multiple of the fundamental, when it starts and how fast it fades; then evenly spaced sidebands (FM / AM), pairs around a missing carrier (ring modulation) and a best guess at the synthesis.
# 300.0 ms from 0.0 ms, 48000 Hz; levels in dB (full-scale sine = 0)
# fundamental: 1065 Hz; inharmonic share: 100%; tonal share of energy: 100%
# dB = average level over the view, peak dB = loudest moment of that line
```text
Hz      | dB    | peak dB | x f0 | starts ms | ends ms | decay to -20 dB, ms
1065    |  -7.5 |    -7.4 |    1 |       0.0 |   300.0 | does not fade
1145    | -14.7 |   -14.3 |    - |       0.0 |   300.0 | does not fade
985     | -14.7 |   -14.4 |    - |       0.0 |   300.0 | does not fade
1225    | -28.4 |   -27.4 |    - |       0.0 |   300.0 | does not fade
905     | -28.4 |   -28.2 |    - |       0.0 |   300.0 | does not fade
1305    | -45.8 |   -40.8 |    - |       0.0 |   300.0 | does not fade
825     | -45.8 |   -43.5 |    - |       0.0 |   300.0 | does not fade
sidebands: around 1065 Hz every 80.0 Hz, 6 lines, orders 1,2,3; guess: FM (sidebands up to order 3)
guess: FM tone -- evenly spaced sidebands (80.0 Hz apart) around 1065 Hz
```
End of partials.
````

`compare(e1, e2)` — E2: тот же тон с экспоненциальным спадом:

````text
Comparison of two sounds, a and b, aligned in time. First the measured properties side by side, then a difference spectrogram: each cell says which sound is louder in that time slice and frequency band.
# b is aligned +0.0 ms against a (start); window 0.0-100.0 ms after the aligned start
# difference grid: "0" = within 3 dB, "a"/"b" = a/b louder by 3-9 dB, "A"/"B" = by more than 9 dB, "." = both silent
```text
measure               | a          | b          | a - b
whole LUFS            | -12.0      | -17.5      | 5.44
true peak dBTP        | -4.02      | -6.38      | 2.36
envelope              | gate-hold  | hit-decay  | differs
attack ms             | 1.50       | 1.00       | 0.50
hold ms               | 47.0       | 21.5       | 25.5
cut dB                | 24.8       | 0.00       | 24.8
decay dB/ms           | -2.28      | -0.29      | -1.99
tail ms               | 23.5       | 77.5       | -54.0
steps                 | 0          | 0          | 0
glides                | 0          | 0          | 0
f0 Hz                 | 1000.0     | 1000.0     | 0.01
...
```
End of compare.
````

`summarize([e1, q2, s3], names=[...])` — Q2: колокол:

````text
Summary of a set of sounds, one line per sound: length, levels (peak, true peak, loudness), brightness (spectral centroid), stereo correlation, envelope shape and a guess at the spectrum.
# 3 sounds; LUFS = loudness of the whole sound (BS.1770, no gating); corr: 1 = mono, 0 = wide, -1 = opposite polarity
```text
name                 | ms     | Hz    | ch | peak dBFS | TP dBTP | LUFS  | centroid Hz | corr  | envelope    | attack ms | hold ms | f0 Hz | spectrum guess | warnings
gate                 |  100.0 | 48000 |  1 |      -4.0 |    -4.0 | -12.0 |        1000 |  mono | gate-hold   |       1.5 |    47.0 |  1000 | pure tone      | -
bell                 |  600.0 | 48000 |  1 |      -0.1 |    -0.1 | -14.8 |        2655 |  mono | hit-decay   |       0.0 |   105.0 |     - | inharmonic/bell-like | -
antiphase            |  200.0 | 48000 |  2 |      -6.0 |    -6.0 |  -6.0 |        1000 | -1.00 | sustain     |       0.0 |   200.0 |  1000 | pure tone      | antiphase in 500-1000 Hz: corr -1.00; antiphase in 1000-2000 Hz: corr -1.00; mono fold-down loses 60.0 dB
```
End of summarize.
````

## Ошибки

Всё, что выходит наружу, — подклассы `AudioError`:

- `MalformedError` — вход битый или не того формата;
- `UnsupportedError` — формат распознан, но эта разновидность не поддержана;
- `LimitExceededError` — сработала защита (`.hormone`: `'serotonin'` — непомерная работа,
  `'cortisol'` — память; `.op` — операция);
- `DecodeError` — факт не сошёлся с заявленным;
- `ArgumentError` — неверный аргумент вызова; наследует и `ValueError`, и `TypeError`;
- `NeedsResetError` — состояние потокового декодера не гарантировано, нужен `reset()`.

## Защита от враждебного входа

Защиту даёт вегетативная система: существо (`Homeostasis`) с запасом шагов работы (серотонин) и потолком
живой памяти (кортизол). Каждая операция платит до работы и заряжает память до выделения. Жёстких
потолков на размеры нет. Ручки хозяина — `Limits`:

| Поле | По умолчанию | Смысл |
|---|---|---|
| `calm` | `1.0` | множитель 0..1000: во сколько раз больше работы и памяти существо готово вынести |
| `step_budget` | `None` | запас шагов явно (иначе `S0_DEFAULT × calm`) |
| `max_output_bytes` | 2 ГиБ | база потолка памяти; потолок = база × `calm` |
| `mem_kill` | `False` | `True` — при выходе за потолок памяти `SystemExit` вместо `LimitExceededError` |

Одно существо можно протянуть через цепочку вызовов (`state=`) или через `WorkContext(calm=...)`.

## Файл окнами и звук кусками

Источник (`src`) — одно из трёх:
- `bytes` / `bytearray` / `memoryview` — как раньше;
- объект с `size` (int) и `read(offset, n) -> bytes` (короче `n` — только у конца файла);
- путь (`str` / `os.PathLike`) — файл открывает дверь хоста `file_open(path)` (тот же контракт).

Либа читает окнами по 1 МиБ только нужное: шапку, оглавление, кадры по ходу декода. `decode(src)`
возвращает `Sound` целиком, бит в бит как у байтов (вход в память не поднимается). `probe(src)` и
`sniff(src)` — те же результаты, что у байтов.

`open_file(src, *, block_samples=4096, limits=, state=)` → `AudioFile`:
- `read()` → `AudioBlock` или `None` в конце; итерация `for blk in f`;
- `AudioBlock`: `tracks` (по `Track` на канал), `start_sample`, `sample_count`, `sample_rate`, `sample_format`,
  `channels`, `channel_roles`, `settled`, `format_changed`; `to_sound()`;
- `seek(ms)` или `seek(sample=n)` → позиция в отсчётах, с которой пойдёт следующий блок (за концом — блоков нет);
- `position`, `info` (`FileInfo`: формат, кодек, частота, каналы, формат отсчётов, `duration_samples`, если
  известна дёшево, `seek_note`), `probe()` (как `probe(bytes)`), `close()` / `with`.
Блоки подряд без перемотки — ровно `decode()`. Отдельного процесса нет: синхронный итератор.

| Формат | Перемотка |
|---|---|
| WAV | точно, по смещению |
| FLAC | точно; по SEEKTABLE — сразу, без неё — декод от начала с отбросом |
| MP3 | точно по номеру кадра (оглавление кадров — сканом заголовков, без декода) с разогревом резервуара |
| AAC (ADTS) | так же; LC — точно, SBR/PS — с признака `settled` |
| Ogg Opus | по granule страниц с разогревом 80 мс; позиция точная, звук близкий, но не бит в бит (`settled=False`) |

Кодирование кусками: `open_encoder(format, *, sample_rate, channels, sample_format='s16', options=None,
total_samples=None)` → `AudioEncoder` с `write(block) -> bytes`, `finish() -> bytes`, `header()`;
`encode_iter(blocks, format, options=None, *, total_samples=None)` — генератор байт (параметры — по первому
блоку). WAV и MP3, выход байт в байт как `encode()`. WAV без `total_samples` пишет в шапке размеры-заглушки,
точная шапка (44 байта) — `header()` после `finish()`.

## Дверь хоста

Декод, кодирование, монтаж, DSP и визуализация — чистые вычисления над байтами и объектами. Мира
либа не касается. Исключения два: `open_stream_async` работает в отдельном процессе, а процесс запускает
хозяин; путь к файлу открывает хозяин (`file_open`).

- `host.py` — контракт `HostMethods`. Два необязательных метода: `open_worker(module, args)` —
  запустить `python -m <module> <args>` и вернуть канал с методами `write` / `read_exactly` / `close`;
  `file_open(path)` — открыть файл и вернуть источник (`size`, `read(offset, n)`, `close()`).
- `set_host(door)` / `get_host()` — подставить дверь хоста (`None` — вернуть дверь по умолчанию).
- `host_default.py` — дверь по умолчанию на stdlib (asyncio, subprocess, файл через `open`); грузится лениво.
- `stream/worker_main.py` — точка входа процесса декода, помечена как внешняя среда.
- Без `open_worker` у двери асинхронный вход даёт `UnsupportedError`; без `file_open` — путь вместо байт
  или источника. Остальная либа работает.

## Потоки

Своих потоков и пулов либа не создаёт. Общее состояние модулей либо строится при импорте, либо
кэшируется так, что значение достраивается целиком и публикуется одной записью (кортежи); это безопасно
и без GIL. Объекты декодеров, `AudioFile`, `AudioEncoder` и существо — на одного пользователя.

## Чего не умеет

- Контейнеры MP4/M4A и Matroska не разбирает: их пакеты подаются в потоковый вход снаружи. Vorbis и FLAC в Ogg не поддержаны.
- AAC: только LC-ядро (Main/SSR/LTP/LD/ELD — нет), каналы — моно и стерео, кадры по 960 отсчётов — нет.
- MP3: смешанные блоки MPEG-2/2.5 декодируются как тишина той же длины; кодирование — только 44.1 кГц
  (MPEG-1) и 22.05/24/16 кГц (MPEG-2, длинные блоки), моно или стерео, без тега задержки для
  бесшовного воспроизведения.
- Opus: без FEC (LBRR); семейства маппинга 2/3 (амбисоника) не поддержаны; переходы режимов без
  redundancy маскировкой не сглаживаются.
- HE-AAC v2: разность каналов (side) PS не совпадает с другими декодерами бит в бит (на слух неразличимо).
- Анализ коротких звуков не синтезирует звук и не рисует картинки; фазовую связь линий не измеряет; не
  разделяет источники и не распознаёт, что за предмет звучит.
- FLAC и Opus не кодирует. Ресемплинг — линейная интерполяция без антиалиасингового фильтра.
- Скорость — чистый Python (стерео 44.1/48 кГц, одно ядро): FLAC ~7×, AAC-LC ~4×, Opus ~2.5×, MP3 ~2× быстрее
  реального времени; HE-AAC v1/v2 — около реального времени (0.8–0.9×).
