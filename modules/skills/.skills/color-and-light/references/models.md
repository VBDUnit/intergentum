<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Express color and light in a generator

## Before the first backend-specific prompt

1. Find the actual route, model, version and exposed settings in the current tool description or authorized backend documentation. The assistant reading this skill may be a different model from the generator.
2. Start with a plain-language description of a visible relationship. For example, “A dark blue room, a small warm lamp on the left revealing the keeper's hands, and a cool bright window behind.” Choose the order that makes the request clearest.
3. Use color references, hex, weights, negative prompts or parameter ranges only after confirming support in the active route. Treat a prompt as a request for an appearance. Check exact swatches on the output.
4. Make a small comparison when unsure. Hold framing and other settings fixed where possible. Change the description of one surface or light source and compare the same region.

## What to look up for common routes

| Route | Check in its current tool or documentation |
| --- | --- |
| FLUX | Whether the specific endpoint accepts reference images or palette controls, and how it handles plain color names and hex text. |
| Midjourney | Whether the active version and mode expose image or style references, weighting or exclusions, and the accepted form. |
| Stable Diffusion or an SD-derived workflow | Which checkpoint, conditioning, regional controls and negative inputs this workflow exposes. Confirm what a particular parameter controls before copying a range. |
| LTX-Video or another video generator | Which prompt and reference inputs are available. Inspect whether the same material and the lighting direction stay consistent across key frames. |

## When the result misses

- **Color on the wrong object.** Give the surface and its color together. Name where the competing color goes. Use region controls if the current route explicitly supports them.
- **A flat result.** Name the source and which plane should light up or fall into shadow. Compare a preview for the intended contour.
- **A reference color shifts.** Compare the swatch on the intended surface. If an exact brand or category color is required, use a controllable graphic or editing stage when available.
- **Darkness hides required detail.** Name what should remain visible, such as the rim of a cup or the text on a sign. Try a local source or background edge.
- **Style keywords overwhelm the subject.** Describe the intended light, dominant fields and local accents. Check the result before adding more style terms.
