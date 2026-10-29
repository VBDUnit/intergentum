<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# What each generator understands

Contents: 1 Flux · 2 Midjourney · 3 Stable Diffusion · 4 LTX-Video · 5 Unknown generator · 6 Failures and fixes · 7 Priority order

## 1. Flux
- Best color control; reads hex codes directly: "a vase with a smooth gradient from #47FF8A to #E0FF47, bright pink flowers (#FF008C)".
- Also reads natural color words, film stock names, structured palettes.
- Natural prose, 30–80 words.
- **No negative prompts.** Describe what you want, never what to avoid.

## 2. Midjourney
- Hex codes help a little but are unreliable for exact colors.
- Strongest color control: a swatch image (solid color blocks on white) attached as a style reference (`--sref`), plus named colors in the text.
- For color-critical work: `--style raw` and a low `--stylize` (0–50).
- Negatives through `--no` ("--no painting").
- Multi-prompt weights against bleeding: "blue eyes ::2 white dress ::2".
- "golden hour" adds a setting sun and a gold wash over other colors; "Rembrandt" may give a painting — add "--no painting".
- Evocative color names draw objects: use "cerulean", "smalt", not "Tropical Rain Forest".

## 3. Stable Diffusion
- **No hex codes at all.** Use words: "pastel pink", "burnt sienna", "dusty rose".
- Full negative prompt support, and it matters here.
- Weights: "(god rays:1.5)".
- Per-object colors: the Regional Prompter extension or BREAK tokens.
- Dark scenes are hard (the training set is biased to well-lit pictures): describe the darkness and, if available, use a noise-offset model ("dark studio, rim lighting, dimly lit, low key").
- CFG 5–8 for photorealism; above ~10 colors oversaturate.

## 4. LTX-Video
- Descriptive color language and film stock references; no hex codes.
- Put color into the visual style part: "soft contrast, rich primaries, Kodak 2383 print look", "warm color grading with teal shadows".
- Anchor light to physical sources in the scene.

## 5. Unknown generator
Plain descriptive words, two or three named colors with roles, one light idea, no hex codes, no negatives, no special syntax.

## 6. Failures and fixes
| failure | cause | fix |
|---|---|---|
| flat, over-lit | light not specified, the model falls back to even light | name source, direction, quality: "warm directional light from a window on the left" |
| contradictory shadows | objects lit from different sides | one direction: "single hard light from the upper left, casting shadows to the lower right" |
| over-stylized | vague "cinematic" or "dramatic" lighting | concrete: "single hard light from the right at 45 degrees, deep shadows on left" |
| average, confused look | conflicting light terms | one light idea per prompt |
| oversaturated | high CFG (SD), default stylize (Midjourney), chained image-to-image | CFG 5–8; `--stylize` 0–50; SD negatives "oversaturated, HDR, garish colors" |
| muddy, washed out | too many competing colors, vague words | two or three colors; stronger contrast words; SD negatives "dull, desaturated, bland, bad colors" |
| color on the wrong object | bleeding (SD) | Regional Prompter or BREAK; Midjourney weights `::` |
| orange or plastic skin | training bias | "natural skin tones, accurate skin color"; SD negatives "unnatural skin tones, orange cast, plastic, CGI" |
| scene not dark enough | bias to well-exposed pictures | "deep shadows obscuring most of the scene, single focused beam on subject, predominantly dark" |

## 7. Priority order
1. Light direction and quality — the biggest single gain.
2. Two or three named colors with proportions.
3. One film stock or color grade as an anchor.
4. The syntax of the model: hex in Flux, swatch reference in Midjourney, weights and negatives in SD, film stock names in LTX-Video.
