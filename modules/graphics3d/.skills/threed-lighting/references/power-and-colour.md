<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Starting a lighting test

Start with the surface the camera must describe. For a matte surface judge the modelling gradient and cast shadow. For a polished object look at what the curved surface reflects. A broad panel and a nearby dark area produce a legible edge in that reflection. Fix the camera and exposure while comparing changes.

## Measured starting points

One scene unit is one metre in the following test. A 50 cm square plane has linear diffuse base colour (0.18, 0.18, 0.18) and roughness 1. The source faces the centre along the card normal. A 30 cm orthographic frame observes the centre from 1 m above the card, offset 4 cm sideways. Use scene lighting with auto exposure off and zero manual compensation. The table gives the median red sRGB code in the central 4×4 pixels of a 40×40 frame. The scanline viewport and RAYCAST gave matching codes.

| Source | Emitting size or cone | Distance | Facade energy | Default world | Black environment |
| --- | --- | ---: | ---: | ---: | ---: |
| AREA | 10 cm square | 25 cm | 1 W | 166 | 133 |
| AREA | 40 cm square | 1 m | 16 W | 166 | 134 |
| AREA | 80 cm square | 2 m | 64 W | 166 | 134 |
| POINT | Omnidirectional | 1 m | 40 W | 148 | 108 |
| SPOT | Full cone 45°, axial sample | 1 m | 40 W | 148 | 108 |
| SUN | Angular diameter 0.526° | Distant | 3 W/m² | 146 | 104 |

The table is a calibration on a matte card with fixed exposure. The watts are optical watts at the facade. An electrical bulb's rating includes heat and depends on its efficiency. Use `scene.unit_settings.scale_length` for metres per scene unit. The same 250 mm distance is 0.25 m. In a separate 64×64 check the centre reading matched between equivalent metre and millimetre scenes for each of AREA, POINT, SPOT and SUN on scanline, RAYCAST and CYCLES.

## Calculate a starting power

For a square AREA scaled to the same apparent width, multiply its side and its distance by `k`, then its power by `k²`. For a rectangle scale **both** sides. This preserves the solid angle and radiance seen from the target at the same incidence. Moving a fixed-size panel close to a face changes that angle, shadow softness and the reflected shape. Use a frame for the new geometry.

Use `calculate` (TyphonLight) when available, or use the same expression in your ThreeD script. Supply the distance from the saved scene. This example starts from the 10 cm / 25 cm / 1 W card measurement and places the panel at 750 mm.

```yaml
tool: calculate
inputs: |-
  distance_units: 750
  metres_per_unit: 0.001
  fill_stops: 2
expression: |-
  k = distance_units * metres_per_unit / 0.25
  key_w = 1.0 * k**2
  f"side_m={0.10*k:.2f} key_W={key_w:.2f} fill_W={key_w / 2**fill_stops:.2f}"
```

This gives a 0.30 m square, 9 W key and 2.25 W fill **if both lights have the same size, distance and incidence**. Watts compare unequal rigs poorly. In a studio, starting the fill 1–2 stops below the key means about half to a quarter of its contribution on the surface. Judge each contribution on the same patch at fixed exposure. Adjust the fill for distance, angle, spill and the shadow detail the shot needs. Convert the calculated side in metres back to scene units before assigning `lamp.data.size`.

| Source | What scales and what to verify |
| --- | --- |
| POINT | At the same surface angle, double the distance and start with four times the optical watts. The source radiates in all directions. Check shadows and occlusion. |
| SPOT | The same distance rule applies on axis. In this facade the axial intensity follows the point-source convention `P/(4π)`. `spot_size` is the **full** angle in radians. Compare off-axis angle with half the cone and allow for the penumbra. |
| AREA | In the facade the reference panel radiance is `P/(π × physical area)`. Check actual sides in metres, orientation and which face emits. A spherical emitter has no back face. |
| SUN | Power is incident W/m². Direction sets shadows and angular diameter sets penumbra. Distance to the sun node has no effect on illumination. |
| World / sky | Environment strength scales incident environment light and reflections. A camera backdrop can have a different brightness. Check the lit surface and what a reflective subject sees. |

## Colour and exposure

For material matching use a neutral key and hold the white balance fixed. For a warm practical try linear RGB (1, 0.55, 0.20), about 3200 K. For a cool window try (0.76, 0.84, 1), about 8000 K. The library neutral at 6504 K is (1, 1, 1). These are relative channels normalized to the largest. Recheck luminance on the same neutral patch after changing colour. A saturated red key may flatten the red channel while the overall frame still looks dark.

Use one broad weak fill to reveal needed detail on the shadow side. Move a narrow rim across the back edge when a dark subject merges with its backdrop. Preserve a dark interval between key and rim on polished materials. For a grounded subject, a readable contact shadow begins at its base. Check receiver placement and material before making the lamp harder.

The explicit render tool uses the saved camera's physical EV100 when present. Its exposure multiplier is 1/(1.2 × 2^EV100), otherwise 1. Shaded frames use automatic exposure by default. The scene saves bpy.context.scene.view_settings.auto_exposure and its exposure compensation in stops (+1 doubles linear brightness). To compare lighting, save one control revision with a usable fixed gain before changing any lamp:

```python
view = bpy.context.scene.view_settings
view.auto_exposure = False
view.exposure = 0.0  # Example manual compensation. Choose it once on the control.
```

Render A from that revision. Derive B from A, change one lighting factor and render with the same camera, physical EV100, engine, crop, tone mapping and seed where applicable. Equal compensation with auto exposure still enabled lets the meter choose a different gain in each frame. For an ordinary auto-exposed delivery, restore the intended scene settings in a separate revision and inspect its actual PNG.

Standard lighting and labelled views serve geometry checks. For an almost white or black ordinary frame compare the same view and physical setup at a small size first. Use images-color-diagnostics for a waveform on the subject and a second measurement on the background.

See the [six rendered examples and their scripts](../scripts/INDEX.md#visual-comparison) to compare key, fill, colour and rim on the same subject.
