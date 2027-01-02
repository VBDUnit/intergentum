<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Add a native Excel table and a list of allowed values

Use `run_python` with `packages: Documents`. Use `paths: stock.xlsx rw` for this trial. Choose a fresh file in both the call and the script.
For an existing file, open the selected version with `load_workbook(source)`, select the
sheet by name and inspect the headers and `ws.tables` first. Use a fresh output name.
For example, declare `stock.xlsx r` and `"stock copy.xlsx" rw` on separate lines in `paths` to read
the original and reopen the saved copy. See `describe_package` for `Documents`, section `xlsx_more`.

```python
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.datavalidation import DataValidation

book = Workbook()
ws = book.active
ws.title = "Stock"
ws.append(["Item", "Status"])
ws.append(["Paper", "Ready"])
table = Table(displayName="Inventory", ref="A1:B2")
table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium9", showRowStripes=True)
ws.add_table(table)
dv = DataValidation(type="list", formula1='"Ready,Ordered"', showErrorMessage=True)
ws.add_data_validation(dv)
dv.add("B2:B20")
print("table range", ws.tables["Inventory"].ref)
path = "stock.xlsx"
book.save(path)
check = load_workbook(path)["Stock"]
assert check.tables["Inventory"].ref == "A1:B2"
assert check.data_validations.dataValidation[0].sqref == "B2:B20"
publish_result("checked", check["B2"].value)
publish_result(file=path)
```

Use unique text headers and a table name unique across the workbook. To extend this table
after filling the next row, set `ws.tables["Inventory"].ref = "A1:B3"`. Check validation
ranges separately. A list constrains later input in Excel. Verify existing values yourself.
