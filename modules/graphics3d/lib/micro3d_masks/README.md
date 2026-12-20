<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# micro3d_masks 1.1.0

Общая либа фасада ThreeD и кода модуля `graphics3d` над одной сценой micro3d. Обычный Python:
только `micro3d` и stdlib (без TyphonHeavy, `facade_kit`, файлов и шрифтов). Импорт по короткому
имени: `import micro3d_masks as mm`.

`micro3d` берётся из соседней папки, когда `lib/` — пакет (`from .. import micro3d`), иначе по
короткому имени (`import micro3d`) — одно место, `_lib.py`.

## Таблица осей

Одно место — таблица «ось масок → ось либы со знаком»:

```python
mm.set_axes({"x": "+x", "y": "-z", "z": "+y"})   # умолчание (то же, что set_axes(None))
mm.get_axes()                                     # текущая, копия
```

Читается: «X масок — это +X либы, Y масок — −Z либы, Z масок — +Y либы». Из неё выводится всё:
матрица `R` (`matrix()`), точки и векторы (`to_lib` / `from_lib`), поворот контейнера на рендер
(`container_rotation() = R`), поправка генератора (`generator_fix() = Rᵀ`), перестановка
масштаба, направления и «верх» кадра видов. Отдельных констант (`+90° X`, `(x, z, −y)`) нет.

Ошибка — `ValueError` с английским текстом, таблица при этом не меняется:

| что | текст |
|---|---|
| не три ключа x, y, z | `the axes table maps each of 'x', 'y', 'z' of the masks to a library axis with a sign…` |
| значение не «знак + ось» (`'z'`, `'+w'`, `5`) | `axis 'y': the value is a sign and a library axis, such as '+y' or '-z' (got 'z')` |
| одна ось либы дважды | `library axis 'x' is used twice in the axes table` |
| верх масок не в верх либы (`z` не `'+y'`) | `the masks' up axis z must be the library's up '+y' (got '+x'): micro3d primitives, the ground and default lights stand on +y` |
| зеркало (det = −1) | `the axes table is a mirror (determinant -1): it would turn faces inside out; flip the sign of one axis to make it a rotation` |

Что таблица меняет на деле. Верх зафиксирован (`LIB_UP = "+y"`: генераторы, пол и свет либы стоят
по +Y), поэтому свободны только X и Y масок — какой стороной генератор либы (Cylinder, Cone,
Teapot, Torus knot…) повёрнут к «переду» маски и как названы его грани. Положения, позы, кадры,
виды и файлы при любой верной таблице одинаковые (проверено на трёх таблицах).

Файлы glTF/3MF от таблицы не зависят: их оси — `FILE_AXES` (как пишет Blender: X → X, Y → −Z,
Z → Y), `file_rotation()` / `file_fix()`; glb отсюда открывается в Blender как его собственный.

Таблицу задают до работы (настройка модуля). Менять её при живой сцене, собранной по старой
таблице, нельзя: позы узлов уже записаны в старых осях.

## Перечень

### axes — оси

| имя | что делает | сигнатура |
|---|---|---|
| `DEFAULT_AXES` | таблица по умолчанию | `dict` |
| `set_axes` | задать и проверить таблицу (None — умолчание) | `set_axes(table=None)` |
| `get_axes` | текущая таблица | `get_axes() -> dict` |
| `matrix` | R: вектор масок → вектор либы | `matrix() -> ((3), (3), (3))` |
| `to_lib` | точка/вектор масок → либы | `to_lib(v) -> (x, y, z)` |
| `from_lib` | точка/вектор либы → масок | `from_lib(v) -> (x, y, z)` |
| `container_rotation` | поворот контейнера на рендер и виды | `container_rotation() -> Quat` |
| `LIB_UP`, `FILE_AXES`, `file_rotation`, `file_fix` | верх либы; оси файлов glTF/3MF (не настраиваются) | `file_rotation() -> Quat` |
| `generator_fix` | поправка узла генератора | `generator_fix() -> Quat` |
| `generator_scale` / `mask_scale` | масштаб масок ↔ узла генератора | `generator_scale(s)`, `mask_scale(s)` |
| `generator_to_mask` / `mask_to_generator` | локальные оси генератора ↔ маски | `(v) -> (x, y, z)` |
| `euler_to_quat` | Эйлер Blender (рад, XYZ) → Quat | `euler_to_quat(e, order="XYZ")` |
| `quat_to_euler` | Quat → Эйлер XYZ (как `to_euler('XYZ')`) | `quat_to_euler(q) -> (x, y, z)` |
| `quat_mul`, `quat_conj`, `quat_from_matrix`, `quat_from_axes`, `IDENTITY` | кватернионы | `quat_mul(a, b)` = a·b |

### pose — поза объекта маски

| имя | что делает | сигнатура |
|---|---|---|
| `needs_fix` | нужна ли узлу поправка — по начинке: генератор либы (кроме `Text`) или стек над ним | `needs_fix(payload) -> bool` |
| `Pose` | `location`, `rotation` (Эйлер XYZ, рад), `scale`, `quat` (или None), `fix` | `Pose(node, fix=None)` (fix=None → `needs_fix`) |
| `Pose.apply` | записать позу в узел (внутри `scene.edit()`) | `pose.apply(scene, node=None)` |
| `Pose.read` | поза из узла (в т.ч. после `load`) | `Pose.read(node, fix=None) -> Pose` |
| `Pose.node_transform` | (translation, Quat, scale) для узла | `pose.node_transform()` |
| `Pose.mask_rotation` | поворот в осях масок | `pose.mask_rotation() -> Quat` |
| `settle_fix` | генератор стал мешем — запечь поправку в вершины, снять с узла | `settle_fix(scene, node, pose) -> bool` |

Узел генератора: `узел = T · (R_маски · generator_fix()) · generator_scale(S_маски)`. Признак —
начинка, поэтому переживает `save`/`load` без флагов. Если операция схлопнула генератор в меш,
зовите `settle_fix` (фасад зовёт после каждого действия) — иначе `Pose.read` прочтёт меш без
поправки.

### views — рендер в осях масок и виды

| имя | что делает | сигнатура |
|---|---|---|
| `in_lib_axes` | контекст: контейнер повёрнут в оси либы (или файла, axes="file") и «верх» Look-At; на выходе — назад | `with in_lib_axes(scene, container, axes="lib"): …` |
| `VIEWS` | имя → направление взгляда в осях масок (`front` = (0, 1, 0), `top` = (0, 0, −1), `iso`, 8 углов `iso_front_right_top`…) | `dict` |
| `SIX`, `NINE`, `CORNERS`, `PRESETS` | наборы: 6 сторон; 6 + 3 угла; 8 углов; {1, 3, 4, 6, 8, 9, 14} | `tuple`, `dict` |
| `view_direction` | имя или вектор → направление в осях масок | `view_direction(view)` |
| `view_up` | верх кадра в осях масок (как в Blender: +Z; `top` +Y, `bottom` −Y) | `view_up(view)` |
| `make_view` | `View` либы с направлением и верхом кадра из таблицы | `make_view(name, view=None, projection="ortho")` |
| `view_set` | `ViewSet` для `render_views` | `view_set(views=None, n=9, projection="ortho")` |
| `view_camera` | временная камера, кадрирующая сцену с вида | `view_camera(scene, view, aspect=1.0, projection="ortho", focus=None, margin=1.15)` |

`view_set`, `view_camera`, `render`, `render_views`, glTF и 3MF — внутри `in_lib_axes`.

### report — отчёт по-английски

| имя | что делает | сигнатура |
|---|---|---|
| `ReportTextEN` | наследник `micro3d.ReportText`: отчёт `scene.track()` целиком | `ReportTextEN().format(rep)` |
| `ChangesTextEN` | наследник `micro3d.ChangesText`: дельта граней | `ChangesTextEN().format(events)` |
| `finding_text` | находка проверки → строка | `finding_text(finding)` |
| `warning_text` | предупреждение либы → строка | `warning_text(category, text)` |
| `stack_line` | запись `stack_report()` → строка | `stack_line(entry)` |
| `codec_report` | отчёт кодека | `codec_report(report, action, path)` |
| `colour_name`, `COLOURS`, `STACK_CODES`, `ELEMENT_NAMES` | таблицы переводов | — |
| `scene_text` | сцена (по умолчанию — контейнер масок) текстом по-английски = `m3d.text()` | `scene_text(scene, node=None, faces=True) -> str` |
| `scene_text_en`, `TEXT_WORDS` | перевод готового `to_text` | `scene_text_en(text)` |

### files — файлы чужих форматов в осях масок

| имя | что делает | сигнатура |
|---|---|---|
| `READ_FORMATS`, `WRITE_FORMATS`, `Y_UP_FORMATS` | Чтение m3d glb gltf obj stl ply 3mf 3ds dxf sat. Запись без 3ds. Ось Y вверх для glb gltf 3mf | `tuple` |
| `MISSING_FORMATS` | чего нет — текст с рецептом (step, fbx, usd, blend…) | `dict` |
| `FormatError` | нет формата / не пишется (наследник `ValueError`, текст — для агента) | — |
| `format_of`, `check_format` | 'a.GLB' → 'glb'; проверка с рецептом | `check_format(fmt, write=False) -> str` |
| `import_file` | байты → узлы под контейнером; Y-вверх — под обёрткой `<name>_import` с `file_fix()` | `import_file(scene, data, fmt, resources=None, name=None, up=None, container=None, *, smoothing=None) -> (root, report)` |
| `export_file` | сцена/узел → формат; glb/gltf/3mf — с контейнером в осях файла | `export_file(scene, fmt, node=None, name="scene", report=None, container=None, **options) -> bytes \| результат кодера` |

`resources` — {имя: bytes} или функция `(отн. путь) → bytes` (.bin, .mtl, текстуры). Для gltf, obj и sat
`export_file` возвращает результат кодера (`.files`, `.main`, `.report`). DXF записывает контуры в миллиметрах с отчётом об аппроксимации. У SAT один выходной файл, а отчёт
указывает пропущенные тела. Остальные форматы возвращают байты. Параметры включают `binary` и `triangles`
для ply, `smoothing` для obj, `bake_size` для запекания и `unit` для 3mf. Файлы читает и пишет вызывающий.

`EXPORT_OPTIONS` перечисляет параметры обмена по форматам для модуля и фасада. У OBJ при чтении
и записи выбирайте одинаковый режим `smoothing`. В режиме `number` задаётся одна группа,
в `mask` используется 32-битное множество. Для PLY по умолчанию `binary=True` и `triangles=False`.
При загрузке glTF и 3MF в существующую сцену масштаб на корне пересчитывает физические единицы.
Имена импортируемых узлов при коллизии уточняются в отчёте. `select_named(scene, cont, name)`
отклоняет неоднозначный выбор.

### scene — контейнер, единицы, файл

| имя | что делает | сигнатура |
|---|---|---|
| `CONTAINER_NAME` | `"world"` | `str` |
| `container` | узел-контейнер масок (нет — создать) | `container(scene, create=True)` |
| `mask_nodes` | узлы масок под контейнером | `mask_nodes(scene, cont=None) -> list` |
| `unique_name` | имя в духе Blender, свободное под контейнером | `unique_name(scene, base, cont=None)` |
| `UNITS`, `set_units` | `cq`/`cadquery` — 0.001 (мм), `bpy`/`trimesh`/`m3d` — 1.0 (м) | `set_units(scene, mask)` |

## Что в `.m3d`

Ровно сцена либы: корень → контейнер `world` (вне рендера поворот единичный) → объекты масок с
позами; у генераторов в узле поправка осей (признак — начинка); `scene.unit` — метров в единице.
Больше ничего: флагов, таблицы осей, графа нод Blender в файле нет. Поэтому файл тула открывается
скриптом и наоборот, если тул кладёт объекты под `container(scene)`, ставит позы `Pose.apply` и
единицы `set_units` — и обе стороны работают с одной таблицей осей.
