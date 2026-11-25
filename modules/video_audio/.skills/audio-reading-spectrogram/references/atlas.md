# Paired spectrogram atlas

The eight records are generated signals with no recorded speech or instruments. The filenames describe their
designs. Open one named PNG under `assets/` using the skill folder from `load_skill`. The companion native
tables have matching filenames under the `audio-reading-text-spectrogram` skill. Each pair uses the identical
WAV and sample window. Exact renderer settings, PNG size, text step and SHA-256 digests are in [pairs.json](pairs.json).

| Example | Observation and alternatives | Follow-up and remaining uncertainty |
| --- | --- | --- |
| `tone-glide.png` | The line is steady in 24–26 s and rises in 26–27 s. A glide or closely spaced notes can move energy between bands. | Compare the ridge in 25.8–26.5 s with the stable 440 Hz section. Source is `assets/tone-glide.wav` in the text skill. The motion alone does not identify an instrument. |
| `vowel-hiss.png` | The spacing of the lines stays near 140 Hz from the first voiced-shaped section to the second. Brighter regions shift, then a broad high band begins near 1.96 s. Changed resonances or filtering can alter the bright regions. | Compare 0.3–0.6 and 1.2–1.5 s for spacing and band levels. The third section is filtered noise. A real hiss-like feature can also be breath, friction or a cymbal. This chart cannot provide a spoken quote. |
| `pluck-piano.png` | Both attacks begin near the same 330 Hz pitch. The upper lines fade sooner in the first envelope, while the second sustains several lines. A changed strike or damping can change a decay. | Compare envelopes in 0.12–0.60 and 1.65–2.13 s and trace several partials after each attack. The labels describe synthetic pluck and piano models, and do not establish real instrument identities. |
| `bow-breath.png` | The first sustained section has many moving partials, while the second has a steadier pitch and noise around fewer strong lines. Periodic pitch modulation and amplitude modulation can produce different patterns. | Follow one partial through 0.35–1.15 s and compare 1.8–2.6 s for noise between lines. Vibrato and breath-like noise are insufficient to name an instrument. |
| `drum-kit.png` | Isolated events near 0.15, 0.85 and 1.55 s show a low resonance, a wider attack and an upper-frequency tail. The events overlap after 2.15 s. A narrow resonance and filtered noise can both occur in one hit. | Compare the same frequency bands in isolation and in the mix. A short high accent can be a hat model, a click or edited noise. |
| `noise-hum.png` | The first interval has noise across the range, the second has stronger low-frequency content, and the third shows persistent lines at multiples of 120 Hz. Broad noise may be from a source or from filtering in its recording chain. | Compare band levels at 0.3–0.6, 1.2–1.5 and 2.2–2.5 s. Check line spacing for a fundamental. The bright lines alone cannot establish mains interference or the recording environment. |
| `rhythm-mechanism.png` | Repeated attacks in the first half also change pitched lines. The pulses after 2.2 s have fixed bands around 1120 and 2240 Hz. Music and a repetitive mechanism can both have a regular beat. | Follow an upper ridge over at least four events. Compare inter-onset time with changes of pitch. Periodicity alone leaves the source uncertain. |
| `stereo-attack.png` | A short broad burst near 0.52 s is on the right. A left attack near 1.15 s leaves discrete upper lines and a tail. A click and the onset of a struck tone can both appear as a vertical stripe. | Read `assets/stereo-attack.wav` as an attachment and compare envelopes in the two windows using the correct channels. In the text view the bands are power averaged across channels, with per-row balance when available. Neither view identifies a physical source by itself. |

The staged WAVs let you repeat the two worked examples under a normal role. The repository generator
`python -m tests.stand.video_audio.build_atlas --sources DIRECTORY` writes all synthetic source WAVs.
Run it from the repository root. The synthetic signals and renders are CC0-1.0.
