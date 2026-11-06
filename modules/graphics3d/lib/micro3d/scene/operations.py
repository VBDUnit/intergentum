# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.operations — реестр ВСЕХ операций моделирования (АРХ_ДИАГНОСТИКА §1, ТЗ_ДИАГНОСТИКА Д1).

Закон когерентности: у грани одна идентичность (id → цвет → короткое имя) в тексте дельты любой
операции и в кадре, стационарная от операции к операции. Чтобы закон держался для ВСЕХ операций,
их перечень живёт у источника, а наблюдатель (`tests/test_coherence.py`) сверяет его с пакетом:
класс операции вне реестра — красный; запись с `faces=True` без заготовки проверок — красный.

Ключ — полное имя без `micro3d.` (`cad.features.Chamfer`, `scene.scene.Scene.weld`,
`io.obj.decode_obj`): реестр — ДАННЫЕ, он ничего не импортирует (слой ниже всех, кого перечисляет).
Запись: (вид, меняет ли грани, причина — если не меняет).
"""
import types as _types

#: виды операций (ТЗ Д1, таблица)
KIND_CAD = "cad"
KIND_POLY = "poly"
KIND_MODIFIER = "modifier"
KIND_GENERATOR = "generator"
KIND_SCENE = "scene"
KIND_IMPORT = "import"

_NO_FACES_DATUM = "опорный элемент CAD: точка/ось/плоскость/эскиз — граней тела не создаёт"


def _op(kind, faces=True, why=""):
    return _types.MappingProxyType({"kind": kind, "faces": faces, "why": why})


OPERATIONS = _types.MappingProxyType({
    # CAD — наследники core.constants.StackItem
    "cad.features.PointFeature": _op(KIND_CAD, False, _NO_FACES_DATUM),
    "cad.features.AxisFeature": _op(KIND_CAD, False, _NO_FACES_DATUM),
    "cad.features.PlaneFeature": _op(KIND_CAD, False, _NO_FACES_DATUM),
    "cad.features.SketchFeature": _op(KIND_CAD, False, _NO_FACES_DATUM),
    "cad.features.Extrude": _op(KIND_CAD),
    "cad.features.Revolve": _op(KIND_CAD),
    "cad.features.Hole": _op(KIND_CAD),
    "cad.features.Chamfer": _op(KIND_CAD),
    "cad.features.Boolean": _op(KIND_CAD),
    "cad.features.ToPoly": _op(KIND_CAD),
    "cad.features.ToBody": _op(KIND_CAD),
    # полигональные — наследники mesh.polyops.PolyOperation
    "mesh.polyops.MoveVertices": _op(KIND_POLY),
    "mesh.polyops.BevelEdges": _op(KIND_POLY),
    "mesh.polyops.InsetFaces": _op(KIND_POLY),
    "mesh.polyops.ExtrudeFaces": _op(KIND_POLY),
    "mesh.polyops.BridgeFaces": _op(KIND_POLY),
    # модификаторы — наследники scene.modifiers.Modifier
    "scene.modifiers.AutoSmooth": _op(KIND_MODIFIER),
    "scene.modifiers.BevelModifier": _op(KIND_MODIFIER),
    "scene.modifiers.Bend": _op(KIND_MODIFIER),
    "scene.modifiers.Twist": _op(KIND_MODIFIER),
    "scene.modifiers.Taper": _op(KIND_MODIFIER),
    # генераторы — правка параметра наследника GeneratedObject
    "scene.primitives.basic.Box": _op(KIND_GENERATOR),
    "scene.primitives.basic.Plane": _op(KIND_GENERATOR),
    "scene.primitives.basic.Pyramid": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Sphere": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Cylinder": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Cone": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Tube": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Torus": _op(KIND_GENERATOR),
    "scene.primitives.basic.TorusKnot": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Spindle": _op(KIND_GENERATOR),
    "scene.primitives.revolve.Cistern": _op(KIND_GENERATOR),
    "scene.primitives.hedra.Hedra": _op(KIND_GENERATOR),
    "scene.primitives.teapot.Teapot": _op(KIND_GENERATOR),
    "scene.primitives.logo.Logo": _op(KIND_GENERATOR),
    "scene.primitives.text.Text": _op(KIND_GENERATOR),
    # методы сцены, меняющие грани или их назначение
    "scene.scene.Scene.weld": _op(KIND_SCENE),
    "scene.scene.Scene.clean": _op(KIND_SCENE),
    "scene.scene.Scene.auto_smooth": _op(KIND_SCENE),
    "scene.scene.Scene.compute_normals": _op(KIND_SCENE),
    "scene.scene.Scene.convert_to_mesh": _op(KIND_SCENE),
    "scene.scene.Scene.to_poly": _op(KIND_SCENE),
    "scene.scene.Scene.set_material": _op(KIND_SCENE),
    "scene.scene.Scene.remove_node": _op(KIND_SCENE),
    "scene.scene.Scene.add_modifier": _op(KIND_SCENE),
    "scene.scene.Scene.attach_to_multi": _op(KIND_SCENE),
    "scene.scene.Scene.modify": _op(KIND_SCENE),          # дверь poly-операций по коротким именам (ТЗ_MVP М4)
    "scene.scene.Scene.boolean": _op(KIND_SCENE),         # булеан узлов в мире (ТЗ_MVP М4)
    # импорт поверх существующего узла (запасной путь сопоставления по геометрии)
    "io.obj.decode_obj": _op(KIND_IMPORT),
    "io.stl.decode_stl": _op(KIND_IMPORT),
    "io.ply.decode_ply": _op(KIND_IMPORT),
    "io.gltf.decode_gltf": _op(KIND_IMPORT),
    "io.three_ds.decode_3ds": _op(KIND_IMPORT),
    "io.threemf.decode_3mf": _op(KIND_IMPORT),
    "io.m3d.decode_m3d": _op(KIND_IMPORT),
    "io.dxf.decode_dxf": _op(KIND_IMPORT, False, "DXF → сплайны и формы (узлы без граней); грани у них рождает следующая операция"),
})
