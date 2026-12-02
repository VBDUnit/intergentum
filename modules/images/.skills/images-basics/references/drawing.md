<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Draw a readable silhouette

Use this before making a new illustration, icon or character pose. Keep the brief and its target size in view.

1. Name the subject's action with a verb. Decide what the viewer must recognize at the output size.
2. Block in the largest connected shapes. Leave space around and inside them so the head, limbs or tool can be distinguished. If the gesture is weak, move a large shape before adding internal detail.
3. Place overlaps to explain depth. Move contours that touch accidentally. Use a tilt, line of sight or repeated form to guide attention when the brief needs direction.
4. Test the shape in one color and at the intended size. Restore the chosen colors and internal details and check at the same size. For a supplied character, keep its identifying proportions and features where the pose allows.

For a raster, create the canvas with `Image.new` in a saved Pillow script and draw the shapes with `ImageDraw.Draw(canvas)`. If the deliverable must remain editable as vector artwork, prepare an SVG source and render a preview at the target size. The task's file permissions determine where either can be saved.

## Study — a quiet goose and a hissing goose

Keep the frame, body height and line style the same. In the quiet pose, put the body over the feet and bring the head close to the chest. In the hiss, lean the body forward and extend the neck low so a gap opens above the chest. Compare the solid silhouettes. If the poses read alike, adjust the head or body before adding eyes or feather detail.

For a 24-pixel icon, check the gap between the legs and bill against the required background. Enlarge a useful gap or remove a tiny wing line if the reduced image loses the action. Inspect the final-sized output after zooming in to find the cause.

Try the same method on an alert cat. Find which large shapes and spaces convey that gesture for a different animal.
