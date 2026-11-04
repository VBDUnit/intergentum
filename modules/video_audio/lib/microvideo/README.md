<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microvideo

Чтение видеофайлов на чистом Python: открыть файл, перемотать, получить кадр,
пройти кадры по отрезку, получить звук и субтитры. Только stdlib. Необязательное
ядро на Rust ускоряет декодирование H.264 в 6–8 раз.

Предназначена для агентных систем: задачи над видео (разобрать, извлечь кадры,
проанализировать), а не воспроизведение.

## Что внутри

| | |
|---|---|
| **Видео** | H.264: профили Baseline / Main / High, 8 бит, 4:2:0; CAVLC и CABAC, B-кадры, взвешенное предсказание, 8×8, матрицы квантования, несколько слайсов, PCM, долгосрочные опоры |
| **Контейнеры** | MP4, MOV, MKV, WebM, MPEG-TS, M2TS / MTS, сырой поток `.h264` |
| **Звук** | AAC (LC, HE v1, HE v2), MP3, FLAC, PCM, Opus — через библиотеку microaudio, если её даёт дверь хоста |
| **Субтитры** | SRT, ASS/SSA, WebVTT (в MKV), tx3g (в MP4) |
| **API** | синхронный и асинхронный; точная перемотка, шаг вперёд и назад, кадр в готовый буфер RGB |
| **Защита** | вегетативная защита во всех слоях: бомбы по работе и по памяти гибнут до вреда, честная работа проходит |

## Дверь хоста

Во внешний мир либа ходит только через дверь хоста: файлы, ядро Rust, процессы,
общая память, межпроцессная синхронизация, microaudio, число ядер. Контракт —
`host.py` (`HostMethods`), все методы обязательны. Двери по умолчанию нет: до
первого вызова её ставит хозяин. Вне системы — готовая дверь на stdlib:

```python
import microvideo as mv
from microvideo.host_default import DefaultHost

mv.set_host(DefaultHost())            # native=False — без ядра Rust; audio=False — без звука
```

Процессы либа запускает только через дверь. Асинхронная сессия работает в
отдельном процессе, с которым говорит через его стандартные ввод и вывод.

Программа, которая пользуется параллельными режимами с дверью по умолчанию,
должна запускать работу под `if __name__ == "__main__":` (так требует запуск
процессов в Python на Windows и macOS).

## Быстрый старт

```python
with mv.open("film.mp4") as s:
    print(s.info)                        # контейнер, длительность, дорожки, число кадров

    f = s.read()                         # следующий кадр в порядке показа
    img = f.video                        # ImageFrame
    rgb = img.to_rgb()                   # bytearray: width * height * 3

    buf = mv.rgb_buffer(img.width, img.height)
    for f in s.frames(10, 20):           # кадры с 10-й по 20-ю секунду
        f.video.to_rgb(buf)              # в готовый буфер — без выделений памяти

    s.seek(83.5)                         # следующим придёт кадр, видимый в 83.5 с
    back = s.step(-1)                    # кадр назад
```

## Сессия

```python
s = mv.open(source, video=0, audio=0, subtitles=0, options=None, being=None)
```

* `source` — путь (открывает дверь хоста) или байты. Файл читается кусками.
* `video`, `audio`, `subtitles` — номер дорожки среди дорожек своего типа;
  `None` или `False` — дорожка этого типа не нужна (например, кадры без звука).
* `options` — `mv.Options(...)`, ниже.
* `being` — существо защиты вызывающего; без него сессия заводит своё.

| метод / свойство | что делает |
|---|---|
| `info` | `FileInfo`: контейнер, длительность, дорожки по типам, число кадров |
| `read()` | следующий кадр в порядке показа; `None` в конце |
| `frames(start=None, end=None)` | кадры, видимые на отрезке [start, end) в секундах |
| `seek(t, exact=None)` | следующий `read()` вернёт кадр, видимый в момент `t`; `exact=False` — ближайший ключевой не позже `t` |
| `seek_frame(n)` | то же по номеру кадра |
| `step(n=1)` | сдвиг на `n` кадров от последнего отданного |
| `position` | (время, номер) кадра, который вернёт следующий `read()` |
| `video` | то же, но методы возвращают `ImageFrame` |
| `audio` | звук или `None` |
| `subtitles` | субтитры |
| `video_status`, `audio_status`, `subtitles_status` | почему соответствующего нет; `None` — всё есть |
| `close()` | отпустить файл, процессы, память |

Время — точная дробь (`fractions.Fraction`) секунд от начала ролика; на вход —
`int`, `float`, `Fraction` или строка.

`ImageFrame`: `index`, `pts`, `duration`, `is_key`, `width`, `height` (видимые),
`planes` (Y, Cb, Cr без копий; `stride_y`, `stride_c`, `crop_x`, `crop_y`),
`matrix`, `full_range`, `to_rgb(buf=None, being=None, backend="auto")`,
`to_bgr(...)`, `visible_yuv()`, `copy()`. Кадр не обязан переживать сессию:
нужен дольше — `copy()`.

Звук: `s.audio.read(a, b)`, `s.audio.chunks(a, b, seconds=0.1)`,
`sample_rate`, `channels`, `sample_format`. Звук кадра — ровно его интервал.

Звук «как есть» — `s.audio_file(start=None, end=None)`: дорожка самостоятельным
файлом в своём кодеке, без декодирования и перекодирования. Работает в обоих
режимах звука и без microaudio.

```python
f = s.audio_file()                     # или audio_file(10, 20): отрезок по границам пакетов
open("track." + f.extension, "wb").writelines(f.chunks())   # части по ~1 МБ
```

| кодек | файл | `mime` | `extension` |
|---|---|---|---|
| AAC | ADTS (заголовок на кадр из AudioSpecificConfig) | `audio/aac` | `aac` |
| MP3 | кадры подряд | `audio/mpeg` | `mp3` |
| Opus | Ogg Opus (OpusHead, OpusTags, гранулы; обрезка конца — по контейнеру) | `audio/ogg` | `opus` |
| FLAC | `fLaC` + метаданные + кадры | `audio/flac` | `flac` |
| PCM | WAV | `audio/wav` | `wav` |
| прочее (Vorbis, AC-3, ...), звук из TS | `UnsupportedError` «audio codec X is not exported as a file» | | |

Поля `AudioFile`: `codec`, `mime`, `extension`, `sample_rate`, `channels`,
`start`, `end` (фактические границы по пакетам), `packets`; `chunks(size=1 МБ)`
перебирается сколько угодно раз, пока сессия открыта. AAC и MP3 файлом длиннее
дорожки на задержку кодера (ADTS и голый MP3 обрезку не хранят) — до двух кадров
кодека. Асинхронно: `f = await s.audio_file()`, `async for c in f.chunks(): ...`.

Субтитры: `s.subtitles.cues(a, b)`, `s.subtitles.at(t)`.

Асинхронно — те же методы с `await`:

```python
async with mv.open_async("film.mp4") as s:
    f = await s.read()
    async for f in s.frames(10, 20):
        ...
```

## Настройки

```python
mv.Options(backend="auto", parallel="auto", workers=None, exact_seek=True,
           window=None, multiplier=1.0, matrix="auto", audio="decode")
```

| | |
|---|---|
| `backend` | `"auto"` — ядро Rust, если его даёт дверь; `"native"` — только ядро (нет — `UnsupportedError`); `"python"` — чистый Python |
| `parallel` | `"auto"`; `"sequential"`; `"wave"` — волна внутри кадра; `"pipe"` — волна с конвейером; `"shards"` — куски по ключевым кадрам в разных процессах |
| `workers` | число процессов; `None` — по числу ядер от двери |
| `exact_seek` | перемотка по умолчанию точная |
| `window` | сколько последних кадров держать для шага назад; `None` — по бюджету памяти, 4–16 |
| `multiplier` | рычаг защиты для честной ненормально тяжёлой работы (0–1000) |
| `matrix` | цветовая матрица кадров, когда поток её не задал: `"auto"` — по высоте (выше 576 строк — BT.709, как у плееров), `"bt601"` / `"bt709"` — как задано (OpenCV и swscale берут BT.601). Откуда матрица — `VideoFormat.matrix_source`: `"stream"` или `"guessed"` |

| `audio` | `"decode"` — звук отсчётами через microaudio (если её даёт дверь); `"as_is"` — звук не декодируется вовсе: `s.audio` нет, дорожка доступна только файлом через `s.audio_file()` (библиотека звука не нужна) |

Результат не зависит ни от `backend`, ни от `parallel`: кадры одинаковы байт в байт.

## Ошибки

```
DecodeError                     общий предок
 ├── ContainerError              контейнер повреждён или не распознан
 ├── UnsupportedError            кодек или возможность не поддержаны — с причиной
 ├── MalformedError              поток повреждён
 ├── LimitExceededError          защита сработала
 │    ├── SerotoninExhaustedError   работу зациклили или перемололи
 │    └── CortisolExhaustedError    бомба памяти
 ├── SessionClosedError          обращение к закрытой сессии
 ├── ArgumentError               неверный аргумент (также ValueError)
 └── HostError                   дверь хоста не поставлена или отказала
      └── HostNotSetError
```

## Защита

Каждая операция тратит серотонин существа сессии, каждое выделение памяти
заранее поднимает кортизол. Честная работа укладывается с большим запасом
(фильм 2 часа в 4K — около 10% запаса); зацикленный поток, флуд пустых пакетов,
кадр 16k×16k в заголовке, миллион процессов гибнут до того, как беда случилась.
Ручка хозяина — `Options(multiplier=...)` (0–1000, по умолчанию 1): поднимает и
запас работы, и потолок памяти (по умолчанию 1.5 ГиБ). Выгорание —
`SerotoninExhaustedError` или `CortisolExhaustedError`.

## Ограничения

| | |
|---|---|
| интерлейс (PAFF, MBAFF) | видео — «не поддержано» |
| потоки без IDR | «не поддержано» |
| VP8, VP9, AV1, HEVC | «не поддержано»; звук из таких файлов читается |
| Vorbis, AC-3, E-AC-3, DTS | «не поддержано» (зависит от microaudio); файлом «как есть» — тоже нет |
| звук в TS / M2TS | дорожка видна в `info`, пакеты звука не читаются |
| картиночные субтитры (PGS, VobSub, DVB) | «не поддержано» |
| 10 бит, 4:2:2, 4:4:4, SP/SI-слайсы, FMO | «не поддержано» |
| `pic_order_cnt_type = 1` | порядок показа выводится приближённо |
| несколько непустых правок edit list в MP4 | берётся первая, с пометкой в `TrackInfo.extra` |
| `Options(on_error=...)` | только `"raise"` |
| MKV DiscardPadding | не применяется: в конце ролика Opus — до 20 мс тишины |

Нужен Python 3.10+.
