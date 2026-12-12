<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Design a sheet around the next action

Start with the questions a user will ask: Where do I type? Which values can I trust? What changed?
For data entry keep one record per row, one field per column and a stable header row. Keep units in the
heading or number format. Avoid merged headings and blank divider rows inside the sortable range.
For a large model separate instructions, source data and summary when that reduces navigation.

## Make the structure visible

- Use concise sheet names. Label inputs, calculated fields and totals explicitly. Pair any input tint with
  words or a distinct boundary. Use a strong header and a quieter total rule. Keep recurring formats consistent.
- Align text by its starting edge and numbers by place value. Use consistent precision within a comparison.
  Keep numeric values and dates typed. Preserve leading zeros in identifiers. Use a number format for display
  precision and keep the original value. Distinguish missing, zero, pending and inapplicable.
- Size columns for a long realistic name, a negative result and the largest total. Wrap long headers and
  check row height. For long lists freeze headers and key labels if supported. Keep filters over the complete
  range of records with totals outside it. Check sorting on a copy before claiming it works.

## Exercise it like the reader

Example: enter 600 weekday and 200 weekend visits in period one, then 600 and 400. A comparison column
should yield 0 and 200. Check that the total change equals both their sum and the difference of period totals.
Change one input on a disposable copy. Trace the affected formula and verify that unrelated values stay put.
If recalculation is unavailable, inspect formula references and compute expected values independently.
Distinguish a missing cached result from a zero.

Reopen the delivered workbook. Inspect formulas, references, types, formats, filters and frozen positions
where supported. Verify the first and last records and one exceptional row. Check for clipped headings or
values displayed as hashes at normal zoom. If printing matters, check page boundaries and repeating labels.
When the preview cannot show a feature, report the exact remaining application check.
