<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Choose a lighting setup from the shot

Start from the camera, the important surface and the physical scale of the scene. The numbers below are starting points for micro3d. The matte-card measurements in [power and colour](power-and-colour.md) give the exposure and geometry behind them. For a particular brief choose what should be lit, what should remain dark and which shadow or reflection will show that the setup works.

| Shot | First source and balance | What to look for from the camera |
| --- | --- | --- |
| Sunny exterior | Use one SUN for direct light and a sky or world for fill. The measured card starts at 3 W/m² with a 0.53° sun. For a physically calibrated clear-day shot, direct solar irradiance can be several hundred to about 1,000 W/m² on a surface normal to the rays. Pair that scale with an appropriate daylight EV100 and a test frame. | A single coherent cast-shadow direction and readable open shade. Rotate the sun to move the shadow. Repositioning the sun node at a fixed direction leaves it unchanged. |
| Overcast exterior | Start with sky or a broad environment. A world strength of 1 keeps the original map’s level as a first control. A brighter part of the sky on one side can model the form. Compare the same camera with the existing SUN at zero before adding another source. | Soft contact shadows and some separation between upward and vertical faces. If everything looks flat, give the sky directional variation or use a darker side to shape reflections. |
| Daylit interior | Let an opening motivate the key. An inward-facing 0.8 m square AREA at 2 m and 64 W matches the calibrated panel's apparent size. Size a panel to the actual opening and verify the resulting light on an interior surface. | Check that the reveal clears the opening, the panel emits into the room and shadows lead away from the window. World, transmitted daylight and a window proxy can double the fill. Compare them separately. |
| Practical or night interior | Use a POINT for an exposed bulb or a SPOT for a shade directing light onto a table or wall. At 0.5 m, 10 W gives the on-axis card roughly the same irradiance as 40 W at 1 m. Start from the distance to the intended pool of light. | Check the pool reaches the intended surface and shadowed features retain the detail called for. A small warm source and a weaker cool window are one possible colour relationship. Darkness elsewhere can be deliberate. |
| Matte subject or portrait on a stand | Place a broad AREA 30–60° to one side. Size it for the desired shadow edge and calculate watts from distance. For a neutral studio, try a fill contributing 1–2 stops less at the subject. A reflector or world fill may already supply it. | Check the gradient on the lit face, the soft shadow edge and separation of the far side. A second equally strong key can erase the direction. |
| Polished metal or glass | Surround the subject with something to reflect or transmit. Start with a long bright panel beside a dark region. Move the panel until the camera sees its edge along the curve. For glass, light the backdrop or edge that should show through it. | A highlight that describes curvature and a distinguishable dark contour. A clipped reflection beside a black recess calls for changing reflected shapes or fill. Test transmission or bounce on the delivery engine. |

For a deliberately high-key or low-key shot, judge the specified features. A white background or a dark room can stay that way. A broad featureless patch over identifying detail calls for a local change. Check cause in this order:

1. Verify the saved camera, target and visible subject. For directed light inspect the emitting side or cone at the intended surface. A bounce light can correctly face a wall.
2. Check the facade units, distance, emitting size and contributions of the key, fill and world. Avoid estimating a room's power from the size of the whole building.
3. At a fixed manual exposure compare one change on the same patch. Use a neutral material for a lighting control or a known light for a material control.
4. Review the intended delivery exposure and finish. Increase sampling once the shadow and reflection shapes work.

The [script index](../scripts/INDEX.md) has working setups on tabletop, gallery and street scenes.
