<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Edit PowerPoint objects

Open the accepted file with `pptx.Presentation(path)` in a Documents script. Save to a fresh name,
reopen the result and render the changed slides. For shape and chart operations see `pptx_more`.

## Charts

Locate the target by name. Check `shape.has_chart` before using
`shape.chart`. Read `chart.series`, each series' `name` and `values`, and `chart.categories` first.
Choose the same chart family when replacing its data.

- For labels use `CategoryChartData` from `pptx.chart.data`. Set `data.categories`, then
  `row = data.add_series("Units", [3, None, 7])` for three categories. A blank is a gap.
- For numeric distances use `XyChartData` from the same module. Start with `data = XyChartData()`,
  then `series = data.add_series("Samples")` and `series.add_data_point(x, y)` for each pair.
  Read back `chart.series[0].x_values`. For insertion use `XL_CHART_TYPE.XY_SCATTER` from `pptx.enum.chart`.
- `slide.shapes.add_chart(kind, left, top, width, height, data).chart` takes a snapshot.
  For an existing chart created here, call `chart.replace_data(data)` to update the embedded workbook too.
  If custom formulas, a modified workbook or an external source prevent replacement, preserve the original.
  Reopen and verify the series, the axis bounds and the rendered slide.

## Links, shadows and groups

Use `shape.click_action.hyperlink.address` for the whole shape and `run.hyperlink.address` for a word.
Set the address to `None` to clear it. Use `shape.shadow.inherit = False` to suppress theme effects.
Add children to `slide.shapes.add_group_shape().shapes` or edit the existing group in its local coordinates.
For custom outlines see `build_freeform` in Documents section `pptx_more`.
