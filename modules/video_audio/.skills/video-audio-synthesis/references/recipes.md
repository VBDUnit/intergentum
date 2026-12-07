<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Recipes by the role of a sound

Contents: 1. Roles and character · 2. Against the artificial · 3. Recipes (click, hover, notify, success, error,
typing stream, signal, bird, sparkle, whoosh).

Every recipe goes under the blocks of `references/blocks.md` in the same .py file. Run it with `run_python_file` and `packages: Pydub`. It renders,
measures itself with the same library as audio_measure and writes the WAV under `feed_attachments_dir`. The `check:` line is what
to compare with the expected numbers; when they differ, change one knob and render again.

## 1. Roles and character

| role of the sound | pitch | envelope | timbre | stereo, room | level |
|---|---|---|---|---|---|
| answer to a user action (click, hover, press) | may be brighter and higher: it is expected | 5–40 ms, hit-decay or tick | sine or noise band, few lines | nearly mono, no tail | the reference level of the set |
| background event of the system (notification, done) | lower, middle of the range | soft attack 5–10 ms, short tail | sine or triangle, portamento | wide (detune), small room | about 6 dB below user actions |
| stream of frequent events (typing, tokens, ticks) | 1.4–1.8 kHz, the same pitch every time | under 30 ms, no tail | one line plus a little 3rd harmonic and noise; no FM | mono | quiet; a voice limit in the player |
| error, refusal | low (200–400 Hz), angular | gate or pulse train ("tr-r-r") | square or pulse, low-passed | mono | as user actions |
| success | rising third or fifth | soft, with portamento | sine, triangle | wide | as background events |

**Warm, round** — sine or triangle, portamento between notes (notes flow into each other), soft attack, vibrato
4–7 Hz, middle range, thirds and fifths, wide stereo. **Cold, angular** — square or narrow pulse, steps without
glides with 1–2 ms gaps, hard gate without a tail, higher, fourths and octaves, ring modulation, almost mono.

Things that hurt in use:
- 2–8 kHz is where the ear is most sensitive: a pure tone there, ten times a second, becomes an alarm.
- FM or AM at 30–300 Hz reads as roughness: character on a single sound, grating on frequent repeats.
- Random pitch spread in a stream gives random intervals between overlapping sounds, that is beating. For frequent
  sounds keep the pitch fixed and vary the timbre (round-robin).
- Reverb tails of frequent events merge into a band: frequent sounds get no tail.
- The player shifts pitch by playback rate: everything moves, modulation and length too. A sound must survive
  ±1 octave: keep the top line under 10 kHz (no aliasing an octave up) and the bottom over 80 Hz (no infrasound an
  octave down).

## 2. Against the artificial

| gives the machine away | remedy |
|---|---|
| identical repeats | every call a new variant: pitch ±5 %, lengths ±15 %, the bend of a note, level ±2 dB (not for streams: there only timbre) |
| the same sweep shape every time | a contour of 2–4 points, each segment its own curve |
| sterile tone | micro-wobble of pitch about 1 % at 20–80 Hz, level following pitch, attack 2–8 ms |
| square and its harmonics | an almost pure sine, 2nd harmonic 5–15 %, sometimes a second voice +2–4 % |
| "inside the ear" | distance: low-pass, early reflections 8–35 ms, reverb, its own place in stereo |
| digital silence between sounds | a quiet bed under a scene (air, crickets) |

A sine does not reach complex songs and instruments (a nightingale, a violin). For them — recordings under CC0,
public domain or CC BY (CC BY needs the author's credit next to the product), or resynthesis of their pitch and
level contour with your own sine. A sample under any other licence is only for analysis: never ship it or a piece of
it.

## 3. Recipes

### click
Answer to a user action: a short band of noise with a tiny tone, hit-decay, rounded edges.

```python
n = n_of(14)
x = biquad(noise(n, 7), 'bp', 3200.0, 1.2)
t = osc(line([[0.0, 1300.0]], n, 'step'), 'sine', 0.0, 0.5)
x = [a + 0.6 * b for a, b in zip(x, t)]
x = fade_edges(scale(mul(x, env_db([[0.0, -90.0], [0.6, 0.0], [14.0, -60.0]], n)), 0.6), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/click.wav', format='wav')
e = seg.envelope_shape()
print('check:', e['guess'], round(e['attack_ms'], 1), round(seg.loudness()['true_peak_dbtp'], 1))
```

### hover
A light, frequent answer to the pointer: one line in the middle range with a little 3rd harmonic, 2 ms attack.

```python
n = n_of(30)
f = line([[0.0, 1600.0]], n, 'step')
x = [a + 0.1 * b for a, b in zip(osc(f, 'sine', 0.0, 0.5), osc(scale(f, 3.0), 'sine', 0.0, 0.5))]
x = fade_edges(scale(mul(x, env_db([[0.0, -90.0], [2.0, 0.0], [30.0, -50.0]], n)), 0.4), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/hover.wav', format='wav')
p = seg.partials()
print('check:', p['verdict'], round(p['f0_hz'] or 0), seg.envelope_shape()['guess'])
```

### notify
A background event: two notes flowing into each other, triangle, low-passed, wide but in phase, a small room.

```python
n = n_of(320)
f = line([[0.0, 523.3], [110.0, 523.3], [150.0, 784.0]], n, 'exp')
env = env_db([[0.0, -90.0], [8.0, 0.0], [140.0, -3.0], [320.0, -60.0]], n)
left = biquad(mul(osc(f, 'triangle', 0.25, 0.5), env), 'lp', 3000.0, 0.707)
right = biquad(mul(osc(scale(f, 1.003), 'triangle', 0.25, 0.5), env), 'lp', 3000.0, 0.707)
left = fade_edges(scale(reverb(left, 0.6, 0.4, 0.0), 0.35), 0.6)
right = fade_edges(scale(reverb(right, 0.6, 0.4, 0.7), 0.35), 0.6)
seg = AudioSegment.from_file(wav16([left, right]))
seg.export(feed_attachments_dir + '/notify.wav', format='wav')
st = seg.stereo_stats()
print('check:', [e['kind'] for e in seg.pitch_events()['events']], round(st['total']['corr'], 2), st['warnings'])
```

### success
A rising third with portamento; round and soft.

```python
n = n_of(260)
f = line([[0.0, 659.3], [90.0, 659.3], [120.0, 880.0]], n, 'exp')
x = mul(osc(f, 'triangle', 0.25, 0.5), env_db([[0.0, -90.0], [6.0, 0.0], [110.0, -4.0], [260.0, -60.0]], n))
x = fade_edges(scale(biquad(x, 'lp', 4000.0, 0.707), 0.5), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/success.wav', format='wav')
print('check:', [[e['kind'], round(e.get('from_hz', 0)), round(e.get('to_hz', 0))] for e in seg.pitch_events()['events']])
```

### error
Low, angular, a pulse train: a square through a low-pass, gated 40 ms on, 15 ms off, gate corners rounded.

```python
n = n_of(220)
x = biquad(osc(line([[0.0, 330.0]], n, 'step'), 'square', 0.0, 0.5), 'lp', 2500.0, 0.707)
g = [1.0 if (i * 1000.0 / SR) % 55.0 < 40.0 else 0.0 for i in range(n)]
x = fade_edges(scale(mul(x, smooth(g, 0.6)), 0.35), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/error.wav', format='wav')
e = seg.envelope_shape()
print('check:', e['guess'], round(e['gate_rate_hz'] or 0, 1))
```

### typing
A stream of frequent events: a short tick, fixed pitch, four timbre variants played in turn (round-robin), and a
scene of twelve ticks 110 ms apart to judge the stream, not the single sound.

```python
n = n_of(22)
ticks = []
for k in range(4):
    f = line([[0.0, 1500.0]], n, 'step')
    x = [a + (0.06 + 0.03 * k) * b for a, b in zip(osc(f, 'sine', 0.0, 0.5), osc(scale(f, 3.0), 'sine', 0.0, 0.5))]
    x = [a + 0.08 * b for a, b in zip(x, biquad(noise(n, 11 + k), 'bp', 2500.0 + 300.0 * k, 1.0))]
    x = fade_edges(scale(mul(x, env_db([[0.0, -90.0], [1.0, 0.0], [22.0, -45.0]], n)), 0.3), 0.6)
    ticks.append(x)
    AudioSegment.from_file(wav16([x])).export(feed_attachments_dir + '/tick_' + str(k + 1) + '.wav', format='wav')
scene = [0.0] * n_of(1400)
for i in range(12):
    scene = put(scene, ticks[i % 4], 110.0 * i, 1.0)
seg = AudioSegment.from_file(wav16([scene]))
seg.export(feed_attachments_dir + '/typing_scene.wav', format='wav')
rows = utils.summarize([AudioSegment.from_file(wav16([t])) for t in ticks])['rows']
print('check:', [round(r['whole_lufs'], 1) for r in rows], seg.envelope_shape()['guess'])
```

### signal
A short jingle: three notes as steps with 2 ms gaps (angular, digital), gate envelope, edges rounded.

```python
n = n_of(240)
f = line([[0.0, 784.0], [80.0, 988.0], [160.0, 1175.0]], n, 'step')
g = [0.0 if (i * 1000.0 / SR) % 80.0 > 78.0 else 1.0 for i in range(n)]
x = mul(osc(f, 'sine', 0.0, 0.5), smooth(g, 0.4))
x = fade_edges(scale(mul(x, env_db([[0.0, -90.0], [1.5, 0.0], [235.0, -6.0], [240.0, -60.0]], n)), 0.45), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/signal.wav', format='wav')
print('check:', [[e['kind'], round(e.get('from_hz', 0)), round(e.get('to_hz', 0))] for e in seg.pitch_events()['events']])
```

### bird
A lively chirp: a pitch contour of three points, about 1 % pitch wobble, level following pitch, a soft attack,
distance by low-pass and a little room. Change the seed and the numbers a little for every variant.

```python
n = n_of(180)
f = fm(line([[0.0, 3200.0], [40.0, 4300.0], [150.0, 2600.0]], n, 'exp'), 45.0, 35.0)
env = env_db([[0.0, -90.0], [6.0, -4.0], [40.0, 0.0], [150.0, -10.0], [180.0, -60.0]], n)
x = [a + 0.08 * b for a, b in zip(osc(f, 'sine', 0.0, 0.5), osc(scale(f, 2.0), 'sine', 0.0, 0.5))]
x = biquad(mul(x, env), 'lp', 6000.0, 0.707)
x = pad(scale(x, 0.4), 150.0)
seg = AudioSegment.from_file(wav16([fade_edges(reverb(x, 0.55, 0.3, 0.0), 0.6), fade_edges(reverb(x, 0.55, 0.3, 0.9), 0.6)]))
seg.export(feed_attachments_dir + '/bird.wav', format='wav')
print('check:', [e['kind'] for e in seg.pitch_events()['events']], round(seg.stereo_stats()['total']['corr'], 2))
```

### sparkle
A digital glint: ring modulation of a triangle by a carrier that is not a multiple of it, fast decay.

```python
n = n_of(150)
x = ring(osc(line([[0.0, 1480.0]], n, 'step'), 'triangle', 0.25, 0.5), 9100.0)
x = fade_edges(scale(mul(x, env_db([[0.0, -90.0], [1.0, 0.0], [150.0, -60.0]], n)), 0.4), 0.6)
seg = AudioSegment.from_file(wav16([x]))
seg.export(feed_attachments_dir + '/sparkle.wav', format='wav')
print('check:', seg.partials()['verdict'])
```

### whoosh
An effect: band-passed noise swelling and fading, moving from left to right.

```python
n = n_of(400)
x = biquad(noise(n, 3), 'bp', 900.0, 0.7)
x = mul(x, env_db([[0.0, -60.0], [260.0, 0.0], [400.0, -60.0]], n))
left = fade_edges(scale(mul(x, line([[0.0, 1.0], [400.0, 0.4]], n, 'lin')), 0.5), 0.6)
right = fade_edges(scale(mul(x, line([[0.0, 0.4], [400.0, 1.0]], n, 'lin')), 0.5), 0.6)
seg = AudioSegment.from_file(wav16([left, right]))
seg.export(feed_attachments_dir + '/whoosh.wav', format='wav')
print('check:', seg.envelope_shape()['guess'], round(seg.stereo_stats()['total']['corr'], 2))
```
