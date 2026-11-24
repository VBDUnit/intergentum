<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Lighting

Choose a source, its direction and apparent size, and the plane, silhouette or reflection it should reveal. Keep camera and materials stable while testing a light change. For a new lighting design, changes to the scene as a whole may be intentional.

## Find a setup by the visible goal

| Goal | Start with | Check before changing more |
| --- | --- | --- |
| Show a product color evenly | Broad frontal or slightly oblique light, with a suitable reference if color fidelity matters | Check the material on the intended background. Add direction if the shape or texture disappears. |
| Show the shape of a matte subject | Move the key to the side and compare the lit plane with its neighbor | A low side light can hide a label. Verify the required text as well as the contour. |
| See the profile of a dark object | Use backlight or place a brighter field behind the relevant edge | Check the interior detail if the brief needs more than a silhouette. |
| See a metal edge | Move a large source or a dark reflecting surface. Keep the camera fixed | Observe where the highlight starts, ends or bends. Global contrast can change the background before it reveals the edge. |
| Make a dark scene readable | Keep deep shadows where desired. Light the face, marking or path the viewer needs | Check the required feature at delivery size. Preserve the intended darkness elsewhere. |

## A vocabulary for specifying light

- **Key** sets the main direction and brightest planes. **Fill** reduces shadow contrast. **Rim** separates a chosen edge. A three-point setup is one way to combine these jobs. Add sources for observable effects.
- **Rembrandt** gives a light triangle on the shadow cheek. **Butterfly** gives a short symmetrical shadow under the nose. **Split** lights about half of the face. **Loop** produces a small angled shadow beside the nose. Specify which face detail matters.
- **Frontal** light reduces shadows that reveal depth. **Side** light emphasizes surface texture or volume. **Backlight** emphasizes silhouette or rim. **Top** light can deepen shadows under brows. **Low** light casts shadows upward.
- **High-key** uses mostly light values. **Low-key** uses broad dark values and selected highlights. **Chiaroscuro** models form through light and dark. **Tenebrism** lets a subject emerge from a largely dark field. Check the specified visible feature in each style.
- **Volumetric light** describes a beam made visible in a medium such as haze. Check that the beam and the subject remain distinguishable.
- **Natural sources** give a starting description. Low sun makes long shadows, overcast light softens them, window light can be directional, and dappled light introduces local bright and dark patches. Name which shadow should change or stay.
- **Temperature** depends on the source and viewing transform. Candlelight, tungsten, daylight and blue twilight are useful descriptions. Use Kelvin for a scene control when the renderer exposes it and you know the white balance or view transform. In a prompt use the specific source and its visible effect.

## Compare two setups

Hold a matte cup, its wall, materials and camera fixed. Compare broad frontal light with side light. Inspect the opening of the handle, the shadow from the rim and the cup's edge against the wall. Pick the setup that serves the brief, whether the priority is the outline or even color rendition. If the background or material changes as well, describe the result as a different setup.

## Example descriptions

- “Broad soft light from the left shows the handle opening. A weak fill lets the label remain legible.”
- “A narrow bright reflection defines the upper rim of the metal mug against a dark wall.”
- “A warm desk lamp lights the hands. Keep the cool window visible and let the rest of the room fall into shadow.”
