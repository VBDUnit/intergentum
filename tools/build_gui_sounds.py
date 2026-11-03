#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пакеты звуков окна gui: `python tools/build_gui_sounds.py <папка исходников>`.

Исходники — готовые WAV (PCM 16 бит) по наборам: `<папка>/<набор>/<ключ звука>.wav`; генераторы самих звуков в репу
не входят (решение владельца 03.11), в репу едут только пакеты. На каждый набор — один файл
`modules/gui/frontend/src/assets/sounds/<набор>.pack`: блок 078 со сжатием (zlib — встроенное сжатие формата), внутри
одно значение `{'format': 1, 'sounds': {ключ: байты WAV}}`. Окно берёт пакет выбранного набора одним запросом,
расжимает встроенным в браузер `DecompressionStream` и разбирает своим читателем 078 (`stream/codec078`).

Обработка каждого звука (без слышимых потерь):
- моно: (L + R) / 2 — где звук, решает движок графа (баланс по месту ноды); пик после сведения возвращается к пику
  исходника (сведение гасит до ~2 дБ на звуках с шириной);
- хвост: всё тише TAIL_DB от пика с конца — срезано, последние FADE_MS — плавное затухание (без щелчка).

Оснастка разработки: файлы читает и пишет сама."""
import array
import math
import os
import sys
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.serialization import kernel_serialize_value_non_atomic  # noqa: E402 — после настройки пути

OUT = os.path.join(ROOT, 'modules', 'gui', 'frontend', 'src', 'assets', 'sounds')
TAIL_DB = -80.0
FADE_MS = 10
FORMAT = 1
USAGE = 'использование: python tools/build_gui_sounds.py <папка исходников: <набор>/<ключ>.wav>'


def read_wav(path):
    with wave.open(path, 'rb') as w:
        if w.getsampwidth() != 2:
            raise ValueError(f'{path}: ждали PCM 16 бит, а не {8 * w.getsampwidth()}')
        channels, rate = w.getnchannels(), w.getframerate()
        pcm = array.array('h', w.readframes(w.getnframes()))
    if sys.byteorder != 'little':
        pcm.byteswap()
    return channels, rate, pcm


def to_mono(channels, pcm):
    """Сведение в моно с возвратом пика к исходному."""
    if channels == 1:
        return array.array('h', pcm)
    peak_in = max((abs(x) for x in pcm), default=0)
    mono = [sum(pcm[i:i + channels]) / channels for i in range(0, len(pcm) - channels + 1, channels)]
    peak_out = max((abs(x) for x in mono), default=0)
    gain = peak_in / peak_out if peak_out else 1.0
    return array.array('h', (max(-32768, min(32767, round(x * gain))) for x in mono))


def trim_tail(mono, rate):
    """Срезать хвост тише TAIL_DB от пика; на конце — затухание FADE_MS."""
    peak = max((abs(x) for x in mono), default=0)
    if not peak:
        return mono
    floor = peak * 10 ** (TAIL_DB / 20)
    end = len(mono)
    while end > 0 and abs(mono[end - 1]) < floor:
        end -= 1
    out = mono[:end]
    fade = min(len(out), int(rate * FADE_MS / 1000))
    for k in range(fade):
        i = len(out) - fade + k
        out[i] = round(out[i] * (1 - (k + 1) / fade))
    return out


def wav_bytes(mono, rate):
    data = array.array('h', mono)
    if sys.byteorder != 'little':
        data.byteswap()
    body = data.tobytes()
    head = b''.join((b'RIFF', (36 + len(body)).to_bytes(4, 'little'), b'WAVE', b'fmt ', (16).to_bytes(4, 'little'),
                     (1).to_bytes(2, 'little'), (1).to_bytes(2, 'little'), rate.to_bytes(4, 'little'),
                     (rate * 2).to_bytes(4, 'little'), (2).to_bytes(2, 'little'), (16).to_bytes(2, 'little'),
                     b'data', len(body).to_bytes(4, 'little')))
    return head + body


def build(source):
    for name in sorted(os.listdir(source)):
        folder = os.path.join(source, name)
        if not os.path.isdir(folder):
            continue
        sounds, raw = {}, 0
        for file in sorted(os.listdir(folder)):
            if not file.endswith('.wav'):
                continue
            path = os.path.join(folder, file)
            raw += os.path.getsize(path)
            channels, rate, pcm = read_wav(path)
            sounds[file[:-4]] = wav_bytes(trim_tail(to_mono(channels, pcm), rate), rate)
        if not sounds:
            continue
        block = kernel_serialize_value_non_atomic({'format': FORMAT, 'sounds': sounds}, compress=True)
        out = os.path.join(OUT, f'{name}.pack')
        with open(out, 'wb') as f:
            f.write(block)
        print(f'{name}: {len(sounds)} звуков, WAV {raw / 1024:.0f} КБ → пакет {len(block) / 1024:.0f} КБ ({out})')


def main(argv):
    if len(argv) != 1 or not os.path.isdir(argv[0]):
        print(USAGE, file=sys.stderr)
        return 2
    os.makedirs(OUT, exist_ok=True)
    build(argv[0])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
