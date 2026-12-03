# Starting a lighting test

Start with the surface the camera must describe. For a matte surface judge the modelling gradient and cast shadow. For a polished object look at what the curved surface reflects. A broad panel and a nearby dark area produce a legible edge in that reflection. Fix the camera and exposure while comparing changes.

## Measured starting points

One scene unit is one metre in the following test. A 50 cm square plane has linear diffuse base colour (0.18, 0.18, 0.18) and roughness 1. The source faces the centre along the card normal. A 30 cm orthographic frame observes the centre from 1 m above the card, offset 4 cm sideways. Use scene lighting and no extra exposure correction. The table gives the median red sRGB code in the central 4×4 pixels of a 40×40 frame. The scanline viewport and RAYCAST gave matching codes.

| Source | Emitting size or cone | Distance | Facade energy | Default world | Black environment |
| --- | --- | ---: | ---: | ---: | ---: |
| AREA | 10 cm square | 25 cm | 1 W | 166 | 133 |
| AREA | 40 cm square | 1 m | 16 W | 166 | 134 |
| AREA | 80 cm square | 2 m | 64 W | 166 | 134 |
| POINT | Omnidirectional | 1 m | 40 W | 148 | 108 |
| SPOT | Full cone 45°, axial sample | 1 m | 40 W | 148 | 108 |
| SUN | Angular diameter 0.526° | Distant | 3 W/m² | 146 | 104 |

Use `distance_m = distance_in_scene_units * scene.unit_settings.scale_length` through bpy. A 250 mm working distance on a millimetre part has the same power requirement as 0.25 m on a metre scene. The Blender-compatible mask uses optical source power. An electrical bulb rating also includes energy dissipated as heat. The point and on-axis spot convention is P/(4π). The panel radiance convention is P/(π × physical emitting area). The SUN setting acts as incident power per square metre. Rotate the sun to change direction. Its angular diameter affects the penumbra.

For a new size, preserve the panel's angle as seen from the subject by scaling its dimensions and its distance by the same factor. Scale watts by the square of that factor. When the panel is close, a change in size alone also changes the reflected shape, shadow softness and brightness. An edge-on panel can miss the part at high power. Check its emitting side and the spot's outer half-angle before increasing energy. Multiple lights, bounce, environment strength, material roughness and exposure all change the displayed result.

## Colour and exposure

For material matching use a neutral key and hold the white balance fixed. For a warm practical try linear RGB (1, 0.55, 0.20), about 3200 K. For a cool window try (0.76, 0.84, 1), about 8000 K. The library neutral at 6504 K is (1, 1, 1). These are relative channels normalized to the largest. Recheck luminance on the same neutral patch after changing colour. A saturated red key may flatten the red channel while the overall frame still looks dark.

Use one broad weak fill to reveal needed detail on the shadow side. Move a narrow rim across the back edge when a dark subject merges with its backdrop. Preserve a dark interval between key and rim on polished materials. For a grounded subject, a readable contact shadow begins at its base. Check receiver placement and material before making the lamp harder.

The explicit render tool uses the saved camera's physical EV100 when present. Its exposure multiplier is 1/(1.2 × 2^EV100), otherwise 1. Shaded frames use automatic exposure by default. The scene saves bpy.context.scene.view_settings.auto_exposure and its exposure compensation in stops (+1 doubles linear brightness). Disable auto exposure to hold a manual setting across lighting comparisons. Standard lighting and labelled views serve geometry checks. For an almost white or black ordinary frame compare the same view and physical setup at a small size first. Use images-color-diagnostics for a waveform on the subject and a second measurement on the background.

See the [examples index](../scripts/INDEX.md) for runnable versions and comparison images.

See the [six rendered examples and their scripts](../scripts/INDEX.md#visual-comparison) to compare key, fill, colour and rim on the same subject.
