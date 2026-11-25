# Native text atlas

Open the needed `assets/*.txt` with `read_file` in the folder of this skill. Each table pairs with the identically
named PNG in `audio-reading-spectrogram`. Both use the same generated WAV and sample window. That skill's
`references/pairs.json` records settings, interval, channels, measured step, format and digests. Its atlas guide
gives the source design and a verification task for each pair.

| Table | What to inspect |
| --- | --- |
| `tone-glide.txt` | Read the rows at 25.50 and 26.00 s. Check the 508 Hz group and the tones column. Use the staged WAV to distinguish a travelling ridge from several simultaneous peaks. |
| `vowel-hiss.txt` | Compare bands in the two sustained sections and then the section near 2 seconds. Check whether tone evidence persists. Do not infer quoted speech from these cells. |
| `pluck-piano.txt` | Compare how many successive rows retain high bands after the two attacks at similar pitch. Use an envelope check before attributing the change to a source. |
| `bow-breath.txt` | Look for sustained cells and changes in tones or noise around them. A coarse step can miss modulation, so check a tighter view if it matters. |
| `drum-kit.txt` | Compare the low groups and upper groups at isolated and overlapping hits. An onset mark does not identify a drum. |
| `noise-hum.txt` | Compare groups at three successive steady sections. Use the ruler and any tones column to distinguish isolated harmonics from a broad spread. |
| `rhythm-mechanism.txt` | Compare both inter-onset gaps and frequency groups in successive pulses. Repetition alone cannot decide the cause. |
| `stereo-attack.txt` | Read the header's power averaging and the balance column. A brief right burst and a left attack have different channel evidence. Use the paired PNG or per-channel envelope for localization. |

For a check on the exact original window, open `assets/tone-glide.wav` as an attachment and request 24–27 s.
The saved view uses six half-second rows. An ordinary tool call may have a different row count, so use its header.
Files in working folders use the same request with `path` in place of `audio`.
