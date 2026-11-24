<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Palettes

Use the swatches as starting points. Assign each to an element, then read the actual result at the intended size. Use hex values where the output accepts exact sRGB colors. For a generator, describe the surface, its color and how prominent it should be. Check the export against any required swatch.

## Starting points

| Brief | First trial | Trade-off and check |
| --- | --- | --- |
| Quiet book page | Warm paper `#F4F1EA`, dark blue-gray type `#283D70`, gold ochre `#C6934B` for a decorative rule | Quiet hierarchy needs strong foreground/background pairs on small type. Use dark underlined text for the link and check the exported page. |
| Monochrome cover | Use one hue and separate title, subject and background by lightness. Start with navy `#15283C`, slate `#54738A` and pale blue `#E3F0F4`. | The large fields can feel cohesive. Check small type and the subject silhouette in the thumbnail. |
| Bright game or event series | Repeat a stable subject color and vary a strong secondary field across the series. Try `#FFD166`, `#17A398`, `#7C4DFF` and deep `#0B0D17` where the brief allows. | Several saturated fields compete for attention. Keep title and action cues easy to locate on each variant. |
| Categorical map | Give each route a stable color across the figure and legend. Use route numbers or distinct line styles at hard crossings. | More identities increase legend lookup. Test whether a selected route can be followed through the smallest export. |
| Ordered data | Give increasing values an ordered perceptual change, such as increasing lightness. A meaningful midpoint can use a diverging scale with labeled endpoints. | Check ordering and midpoint at reading size. Mark exceptional categories separately. |

## Relationships to try

- **Monochromatic** uses one hue across light and dark values. It suits a unified surface or cover.
- **Analogous** uses neighboring hues. Try a leading blue with smaller green and violet elements.
- **Complementary** uses opposed hues. A small coral accent on a muted teal surface can separate a focal point.
- **Split complementary, triadic and tetradic** offer more distinct hues. Give each a job and check the largest adjacent areas before choosing accent sizes.
- **Area** changes how strongly a color reads. 60/30/10 or 80/20 may serve as initial sketches for an uneven balance. Adjust areas when the subject, label or palette calls for it.
- **Temperature** is relative to the neighbor and illumination. Try warm light against a cooler background if it serves the scene, then check material colors and the lightness edge.
- **Grade** choices such as warm amber highlights, muted green shadows or a bleach-bypass look describe an intended result. Verify skin, brand and material colors if their identity matters. Film-stock names can be shorthand when the target workflow recognizes them.

## Foreground and background

For opaque sRGB swatches, compute relative luminance by linearizing each normalized RGB component `c` with `c / 12.92` at `c <= 0.04045` and `((c + 0.055) / 1.055)^2.4` otherwise. Combine linear components with weights 0.2126, 0.7152 and 0.0722. The contrast ratio is `(lighter + 0.05) / (darker + 0.05)`. For transparent text or marks, use their displayed colors on the actual background. Select the required criterion for the element and accessibility standard if one is specified.

On `#F4F1EA`, gold `#C6934B` is about **2.43:1** and dark blue `#283D70` is about **9.35:1**. Try the same gold rule in two page drafts, with a gold link in one and a dark blue underlined link in the other. Read the link at the intended export size. A large decorative rule and a small link have different jobs. A whole-page histogram cannot tell you how those pairs read.

## Exercises

- Trace one route through a six-route map, first in the full export and then reduced. Add a line style or number at a confusing crossing and repeat.
- Give the same subject a quiet one-hue cover and a colorful event poster. Check the title and any required brand swatch in both. Describe the change in visual priority each palette creates.
