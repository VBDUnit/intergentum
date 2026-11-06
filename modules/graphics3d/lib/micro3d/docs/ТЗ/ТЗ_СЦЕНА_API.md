<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ: размещение объектов в сцене и предупреждения

По `АРХ_СЦЕНА_API.md`. Гейты — до кода, журнал — в конце.

## А1. Поза кортежем (АРХ §3)

- `_mk_node` и `set_transform` приводят позу; `add_*` — через них.
- **Гейты** (`tests/test_scene_api.py`): `add_camera(translation=(1,2,3))`, `add_box(rotation=(0,0,0,1))`,
  `set_transform(scale=[2,2,2])` — работают, мировая матрица как у Vec3/Quat; NaN, 2 числа,
  строка — `MalformedError` сразу (не в рендере).

## А2. `Scene.add` и протокол (АРХ §1–§2)

- `SceneObject.accepts_material`, `on_added`, `on_removed`; `Scene.add`; `add_*` — синтаксис над `add`;
  импорты (DXF, 3MF, 3DS, glTF, OBJ, PLY) — через `add`.
- **Гейты:** каждый класс-объект сцены из реестра m3d кладётся `add` (сплайн, форма, облако,
  камера, лампа, генератор, CAD-тело, стек, MultiObject, Empty); материал камере/лампе/сплайну —
  отказ; первая камера через `add` — активная; удаление активной — сброс; сырой меш через
  `add` — номера граней есть; CAD-тело с ошибкой стека — ошибка в `add`; `target` у сплайна —
  связь; `add_*` и `add` — один и тот же узел по содержимому (имя, поза, материал, флаги);
  наблюдатель: в `scene.py`/`factory.py` нет `_mk_node` вне `add` и `_place_node`.

## А3. Предупреждения (АРХ §4)

- `Micro3DWarning`, `GeometryWarning`, `ParallelFallbackWarning`; прежние — наследники; `dimensions`
  у генераторов; предупреждение в `GeneratedObject.__setattr__`.
- **Гейты:** наблюдатель у источника — каждый `warnings.warn(...)` в пакете с категорией-наследником
  `Micro3DWarning`; у каждого генератора `dimensions` объявлены (или пусто с причиной);
  `Sphere(radius=-1)`, `Box(width=-2)`, правка `s.radius = -1`, загрузка `.m3d` с отрицательным
  радиусом — `GeometryWarning` с именем параметра; положительные — тишина.

---

## Журнал (append)

| Дата | Этап | Итог | Стенд | Заметки |
|---|---|---|---|---|
| 2026-10-27 | — | АРХ и ТЗ по решениям Дмитрия (API размещения, предупреждения, поза кортежем) | база — снимок после IO8 | — |
| 2026-10-27 | А1–А3 | Сделано: `core/linalg.as_vec3/as_quat` — приведение позы в `_mk_node` и `set_transform`; `Scene.add` + протокол `SceneObject.accepts_material/on_added/on_removed` (камера — активная, сырая геометрия — номера граней, стеки/CAD/MultiObject — вычисление); все `add_*`, `add_multi`, генераторы — через `add` (`_place_node` → `_node_kw`); импорты DXF/3MF/3DS/glTF/OBJ — через `add`; `Micro3DWarning` + `GeometryWarning` + `ParallelFallbackWarning` (страж `runner` принят с замером), куб/DOF/стек — наследники; `dimensions` у всех генераторов, предупреждение в `GeneratedObject.__setattr__`; persist Mesh/PolyMesh вынесен примесями в `mesh/geometry_persist.py` (предел 2000 строк; слой в check_arch) | test_scene_api 43 ok; objectmodel 93, primitives 214, multiobject 34, modifiers 65, m3d 380, glTF 50, obj 34, ply 33, 3ds 21, 3mf 22, dxf 19, vegetative 63, vegetative_lib 584; check_arch ЧИСТО (157) | Проба знака: Sphere(r<0) — грани наружу, Box(w<0) — внутрь, Torus(r<0) — вперемешку (поэтому предупреждение, а не «вывернуто») |
| 2026-10-27 | стенд | Полный стенд на снимке после IO8 + API сцены + резерв ×10: 2682 + 3813 = 6495 ok, 0 FAIL (на второй дорожке краснеет только test_parallel — как всегда); test_parallel отдельно — 49 ok; check_arch ЧИСТО (157), страж ЦЕЛО, плашки 0 | — | — | — |
