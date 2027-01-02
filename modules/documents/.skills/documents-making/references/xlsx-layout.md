<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Make a working comparison sheet

Use numeric inputs for each period and keep the change in a separate formula column. The headers identify
the inputs and the calculated values even in a monochrome print. The total is outside the data rows.
Run this saved script with `packages="Documents"`. Use `paths: visits.xlsx rw` for this trial. Choose a fresh file in both the call and the script.

```python
from openpyxl import Workbook, load_workbook
from openpyxl.xml.functions import Element
from openpyxl.styles import Font, PatternFill

book = Workbook()
sheet = book.active
sheet.title = "Посещения"
sheet.append(["Дни", "I кв. (ввод)", "II кв. (ввод)", "Изменение, шт."])
sheet.append(["Будни", 600, 600, "=C2-B2"])
sheet.append(["Выходные", 200, 400, "=C3-B3"])
sheet.append(["Всего", "=SUM(B2:B3)", "=SUM(C2:C3)", "=C4-B4"])
sheet.freeze_panes = "B2"
for col, width in [("A", 22), ("B", 18), ("C", 18), ("D", 24)]:
    sheet.column_dimensions[col].width = width
    heading = sheet[col + "1"]
    heading.fill = PatternFill(patternType="solid", fgColor="FF142B45")
    heading.font = Font(bold=True, color="FFFFFFFF")
    total = sheet[col + "4"]
    total.font = Font(bold=True, color="FF142B45")
    total.fill = PatternFill(patternType="solid", fgColor="FFD7F0EB")
for addr in ["B2", "B3", "C2", "C3"]:
    sheet[addr].font = Font(color="FF005D58")
for col in ["B", "C", "D"]:
    for row in [2, 3, 4]:
        sheet[col + str(row)].number_format = "#,##0"
# Compute the initial values for viewers that display saved results only.
before = sheet["B2"].value + sheet["B3"].value
after = sheet["C2"].value + sheet["C3"].value
results = {"B4": before, "C4": after, "D4": after - before}
for row in ["2", "3"]:
    results["D" + row] = sheet["C" + row].value - sheet["B" + row].value
for addr, value in results.items():
    node = sheet[addr].element
    saved = node.find("x:v")
    if saved is None:
        saved = Element("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
        node.append(saved)
    saved.text = str(value)
path = "visits.xlsx"
book.save(path)
total_change = load_workbook(path).active["D4"]
assert total_change.data_type == "f" and total_change.value == "=C4-B4"
assert load_workbook(path, data_only=True).active["D4"].value == after - before
publish_result(file=path)
```

The last block uses the Documents `office_xml` interface to store initial results for this simple new
sheet. Recompute them from the final inputs whenever you rerun it. Never guess a cached number.
Reopen with `load_workbook` in formula mode. Check B3 is the number 200 and D3 contains `=C3-B3`.
Independently sum each period (800 and 1000), then check the change (200). A new formula may have no cached
result until a spreadsheet application recalculates it. Report that limit if relevant. Inspect the widest
header and totals at normal zoom. Use `cell.set_text(value)` to preserve untrusted input as literal text,
including a leading equals sign. Only construct formulas from trusted expressions.
