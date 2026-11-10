<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Synthesis blocks for run_python

Paste the whole block below at the top of your script (run_python, packages "Pydub"), then write the recipe under
it. Every function is plain Python that the run_python language accepts. A signal is a list of floats from -1 to 1
at 48 kHz; a stereo sound is two such lists of the same length.

Language rules that bite here:
- Inside a `def`, write `x = x + 1`, never `x += 1`: there `+=` does not change the local variable. `out[i] += v` on
  a list item works, but the blocks avoid it too.
- Everything is forbidden except what the `run_python` description lists — so no `import`, no `random`, no classes,
  no lambdas, no generator expressions (`(... for ...)`): use list comprehensions. `math` is ready without import. Noise comes from `noise(n, seed)`: the same seed gives the same
  sound.
- A function is called by its name; it cannot be passed as a value.
- Scripts are slow: render each sound short (up to about 1 s; reverb is the slowest block).

| block | what it does |
|---|---|
| `n_of(ms)` | samples in `ms` milliseconds |
| `wav16(chans)` | WAV bytes, 16 bit, from a list of channels; open it with `AudioSegment.from_file(...)` |
| `line(points, n, mode)` | a value over time from `[[ms, value], ...]`: `'step'` holds, `'lin'` slides straight, `'exp'` slides evenly in pitch (use for Hz) |
| `env_db(points, n)` | amplitude envelope from `[[ms, dB], ...]` (0 dB = full, -90 dB = silent) |
| `gate_points(attack_ms, hold_ms, cut_db, cut_ms, tail_ms)` | points of a gate: attack, slightly falling hold, quick cut, short tail |
| `smooth(x, ms)` | one-pole smoothing: rounds the corners of an envelope or a gate |
| `fade_edges(x, ms)` | raised-cosine fade in and out; 0.6 ms removes clicks and keeps a sound angular |
| `osc(freqs, shape, phase, duty)` | oscillator over a frequency list: `'sine'`, `'triangle'` (computed directly, never drifts), `'saw'`, `'square'` with any `duty` (polyBLEP edges, DC removed) |
| `fm(freqs, rate_hz, depth_hz)` | frequency list with a sine wobble: vibrato (4–7 Hz), FM shiver (20–300 Hz) |
| `ring(x, hz)` | ring modulation: multiplies by a sine carrier, lines move to carrier ± f |
| `drive(x, amount)` | soft saturation (tanh): adds harmonics, 1–3 is mild |
| `noise(n, seed)` | white noise, reproducible by seed |
| `biquad(x, kind, hz, q)` | RBJ filter: `'lp'`, `'hp'`, `'bp'` (band-pass, 0 dB peak) |
| `reverb(x, room, wet, spread_ms)` | Schroeder reverb (4 combs, 2 all-passes); a different `spread_ms` per channel gives width |
| `mul`, `scale`, `pad`, `put` | multiply two signals, gain, add silence at the end, mix a signal into a longer one at a time |

```python
SR = 48000


def n_of(ms):
    return int(SR * ms / 1000.0)


def le(value, size):
    return bytes([(value >> (8 * i)) & 255 for i in range(size)])


def wav16(chans):
    # chans: list of channels, each a list of floats -1..1, all the same length -> WAV bytes, 16 bit
    k = len(chans)
    out = []
    for i in range(len(chans[0])):
        for c in chans:
            v = int(max(-1.0, min(1.0, c[i])) * 32767) & 65535
            out.append(v & 255)
            out.append(v >> 8)
    data = bytes(out)
    head = b'RIFF' + le(36 + len(data), 4) + b'WAVEfmt ' + le(16, 4) + le(1, 2) + le(k, 2) + le(SR, 4)
    return head + le(SR * 2 * k, 4) + le(2 * k, 2) + le(16, 2) + b'data' + le(len(data), 4) + data


def line(points, n, mode):
    # points: [[ms, value], ...] in time order; mode 'step', 'lin' or 'exp' (exp: even in pitch, values > 0)
    out = [0.0] * n
    j = 0
    last = len(points) - 1
    for i in range(n):
        t = i * 1000.0 / SR
        while j < last and points[j + 1][0] <= t:
            j = j + 1
        t0 = points[j][0]
        v0 = points[j][1]
        if mode == 'step' or j == last or t < t0:
            out[i] = v0
        else:
            a = (t - t0) / (points[j + 1][0] - t0)
            v1 = points[j + 1][1]
            if mode == 'exp':
                out[i] = v0 * (v1 / v0) ** a
            else:
                out[i] = v0 + (v1 - v0) * a
    return out


def env_db(points, n):
    return [0.0 if d <= -90.0 else 10.0 ** (d / 20.0) for d in line(points, n, 'lin')]


def gate_points(attack_ms, hold_ms, cut_db, cut_ms, tail_ms):
    h = attack_ms + hold_ms
    return [[0.0, -90.0], [attack_ms, 0.0], [h, -2.0], [h + cut_ms, -2.0 - cut_db], [h + cut_ms + tail_ms, -90.0]]


def smooth(x, ms):
    k = 1.0 - math.exp(-1000.0 / (SR * ms))
    out = [0.0] * len(x)
    y = x[0]
    for i in range(len(x)):
        y = y + k * (x[i] - y)
        out[i] = y
    return out


def fade_edges(x, ms):
    m = min(n_of(ms), len(x) // 2)
    out = list(x)
    for i in range(m):
        g = 0.5 - 0.5 * math.cos(math.pi * i / m)
        out[i] = out[i] * g
        out[len(x) - 1 - i] = out[len(x) - 1 - i] * g
    return out


def blep(t, dt):
    if t < dt:
        t = t / dt
        return t + t - t * t - 1.0
    if t > 1.0 - dt:
        t = (t - 1.0) / dt
        return t * t + t + t + 1.0
    return 0.0


def osc(freqs, shape, phase, duty):
    # phase 0..1 at the start: give both channels the same phase; triangle starts at 0 with phase 0.25
    out = [0.0] * len(freqs)
    p = phase
    dc = 2.0 * duty - 1.0
    for i in range(len(freqs)):
        dt = freqs[i] / SR
        if shape == 'sine':
            v = math.sin(2.0 * math.pi * p)
        elif shape == 'triangle':
            v = 4.0 * abs(p - 0.5) - 1.0
        elif shape == 'saw':
            v = 2.0 * p - 1.0 - blep(p, dt)
        else:
            q = p - duty
            if q < 0.0:
                q = q + 1.0
            v = (1.0 if p < duty else -1.0) + blep(p, dt) - blep(q, dt) - dc
        out[i] = v
        p = p + dt
        p = p - math.floor(p)
    return out


def fm(freqs, rate_hz, depth_hz):
    return [f + depth_hz * math.sin(2.0 * math.pi * rate_hz * i / SR) for i, f in enumerate(freqs)]


def ring(x, hz):
    return [v * math.sin(2.0 * math.pi * hz * i / SR) for i, v in enumerate(x)]


def drive(x, amount):
    g = math.tanh(amount)
    return [math.tanh(amount * v) / g for v in x]


def noise(n, seed):
    s = (seed & 4294967295) or 1
    out = [0.0] * n
    for i in range(n):
        s = s ^ ((s << 13) & 4294967295)
        s = s ^ (s >> 17)
        s = s ^ ((s << 5) & 4294967295)
        out[i] = s / 2147483648.0 - 1.0
    return out


def biquad(x, kind, hz, q):
    w = 2.0 * math.pi * hz / SR
    c = math.cos(w)
    a = math.sin(w) / (2.0 * q)
    if kind == 'lp':
        b = [(1.0 - c) / 2.0, 1.0 - c, (1.0 - c) / 2.0]
    elif kind == 'hp':
        b = [(1.0 + c) / 2.0, -1.0 - c, (1.0 + c) / 2.0]
    else:
        b = [a, 0.0, -a]
    a0 = 1.0 + a
    b0 = b[0] / a0
    b1 = b[1] / a0
    b2 = b[2] / a0
    a1 = -2.0 * c / a0
    a2 = (1.0 - a) / a0
    out = [0.0] * len(x)
    x1 = 0.0
    x2 = 0.0
    y1 = 0.0
    y2 = 0.0
    for i in range(len(x)):
        y = b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2 = x1
        x1 = x[i]
        y2 = y1
        y1 = y
        out[i] = y
    return out


def comb(x, delay_ms, feedback, damp):
    d = n_of(delay_ms)
    buf = [0.0] * d
    out = [0.0] * len(x)
    j = 0
    low = 0.0
    for i in range(len(x)):
        y = buf[j]
        low = y + damp * (low - y)
        buf[j] = x[i] + feedback * low
        out[i] = y
        j = j + 1
        if j == d:
            j = 0
    return out


def allpass(x, delay_ms, g):
    d = n_of(delay_ms)
    buf = [0.0] * d
    out = [0.0] * len(x)
    j = 0
    for i in range(len(x)):
        b = buf[j]
        buf[j] = x[i] + g * b
        out[i] = b - g * x[i]
        j = j + 1
        if j == d:
            j = 0
    return out


def reverb(x, room, wet, spread_ms):
    # room 0.5..0.85 (tail length), wet 0..1; pad the dry signal first so the tail fits
    acc = [0.0] * len(x)
    for d in [29.7, 37.1, 41.1, 43.7]:
        acc = [a + v for a, v in zip(acc, comb(x, d + spread_ms, room, 0.3))]
    y = allpass(allpass(acc, 5.0 + spread_ms, 0.7), 1.7, 0.7)
    return [v + wet * 0.25 * r for v, r in zip(x, y)]


def mul(x, y):
    return [a * b for a, b in zip(x, y)]


def scale(x, g):
    return [v * g for v in x]


def pad(x, ms):
    return x + [0.0] * n_of(ms)


def put(dst, src, at_ms, gain):
    k = n_of(at_ms)
    for i in range(min(len(src), len(dst) - k)):
        dst[i + k] = dst[i + k] + gain * src[i]
    return dst
```
