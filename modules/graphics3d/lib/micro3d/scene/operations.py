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

_NO_FACES_DATUM = "a CAD reference element: point/axis/plane/sketch — creates no body faces"


#: контракт осмысленности по умолчанию (АРХ_МЕРЫ_И_СМЫСЛ §6, ТЗ С6): какие находки операция обязана уметь
#: дать. Общие (`NO_EFFECT`, `EMPTY_RESULT`, `DEGENERATE`) выводит сверка реестра; предусловия
#: (`NOT_TOUCHING`, `TOUCH_ONLY`, `SELF_INTERSECT`) проверяет `scene.sense` по записи операции двери.
_SENSE = {KIND_CAD: ("NO_EFFECT", "EMPTY_RESULT", "DEGENERATE"),
          KIND_POLY: ("NO_EFFECT", "DEGENERATE", "SELF_INTERSECT"),
          KIND_MODIFIER: ("NO_EFFECT", "DEGENERATE"),
          KIND_GENERATOR: ("DEGENERATE", "EMPTY_RESULT"),
          KIND_SCENE: (), KIND_IMPORT: ()}
_NO_SENSE_DATUM = "a reference element: creates no geometry — nothing to check"
_NO_SENSE_IMPORT = "import: foreign geometry as is; its defects belong to the scene check (OPEN, INSIDE_OUT…)"


def _op(kind, faces=True, why="", sense=None, sense_why=""):
    """Запись реестра: вид, меняет ли грани (и почему нет), контракт осмысленности `sense` (коды) или
    причина, почему его нет (`sense_why`)."""
    if sense is None:
        sense = () if not faces else _SENSE[kind]
        if not faces and not sense_why:
            sense_why = _NO_SENSE_DATUM
    if kind == KIND_IMPORT and not sense_why:
        sense_why = _NO_SENSE_IMPORT
    return _types.MappingProxyType({"kind": kind, "faces": faces, "why": why, "sense": tuple(sense),
                                    "sense_why": sense_why})


_SERVICE = "a service mesh edit: the result may equal the source — not the agent's miss"
_REPR = "a change of representation (mesh / polygons): the geometry is the same in meaning"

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
    "cad.features.ToPoly": _op(KIND_CAD, sense=("DEGENERATE",)),     # смена представления: грани те же — не NO_EFFECT
    "cad.features.ToBody": _op(KIND_CAD, sense=("DEGENERATE",)),
    # полигональные — наследники mesh.polyops.PolyOperation
    "mesh.polyops.MoveVertices": _op(KIND_POLY),
    "mesh.polyops.BevelEdges": _op(KIND_POLY),
    "mesh.polyops.InsetFaces": _op(KIND_POLY),
    "mesh.polyops.ExtrudeFaces": _op(KIND_POLY),
    "mesh.polyops.BridgeFaces": _op(KIND_POLY),
    # модификаторы — наследники scene.modifiers.Modifier
    "scene.modifiers.AutoSmooth": _op(KIND_MODIFIER, sense=("DEGENERATE",)),   # только нормали: грани те же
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
    "scene.scene.Scene.weld": _op(KIND_SCENE, sense_why=_SERVICE),
    "scene.scene.Scene.clean": _op(KIND_SCENE, sense_why=_SERVICE),
    "scene.scene.Scene.auto_smooth": _op(KIND_SCENE, sense_why=_SERVICE),
    "scene.scene.Scene.compute_normals": _op(KIND_SCENE, sense_why=_SERVICE),
    "scene.scene.Scene.convert_to_mesh": _op(KIND_SCENE, sense_why=_REPR),
    "scene.scene.Scene.to_poly": _op(KIND_SCENE, sense_why=_REPR),
    "scene.scene.Scene.set_material": _op(KIND_SCENE, sense_why="material assignment: the geometry does not change"),
    "scene.scene.Scene.remove_node": _op(KIND_SCENE, sense_why="the node is removed — relations of the removed node are not needed"),
    "scene.scene.Scene.add_modifier": _op(KIND_SCENE, sense=("NO_EFFECT", "DEGENERATE")),
    "scene.scene.Scene.attach_to_multi": _op(KIND_SCENE, sense=("DEGENERATE",)),
    "scene.scene.Scene.modify": _op(KIND_SCENE, sense=("NO_EFFECT", "DEGENERATE", "SELF_INTERSECT")),          # дверь poly-операций по коротким именам (ТЗ_MVP М4)
    "scene.scene.Scene.boolean": _op(KIND_SCENE, sense=("NOT_TOUCHING", "TOUCH_ONLY", "NO_EFFECT", "EMPTY_RESULT", "DEGENERATE")),         # булеан узлов в мире (ТЗ_MVP М4)
    # импорт поверх существующего узла (запасной путь сопоставления по геометрии)
    "io.obj.decode_obj": _op(KIND_IMPORT),
    "io.stl.decode_stl": _op(KIND_IMPORT),
    "io.ply.decode_ply": _op(KIND_IMPORT),
    "io.gltf.decode_gltf": _op(KIND_IMPORT),
    "io.three_ds.decode_3ds": _op(KIND_IMPORT),
    "io.threemf.decode_3mf": _op(KIND_IMPORT),
    "io.m3d.decode_m3d": _op(KIND_IMPORT),
    "io.dxf.decode_dxf": _op(KIND_IMPORT, False, "DXF → splines and shapes (nodes without faces); faces are born by the next operation"),
})


def op_key(obj):
    """Ключ реестра для экземпляра операции (`cad.features.Chamfer`)."""
    t = type(obj)
    mod = t.__module__
    return "%s.%s" % (mod[len("micro3d."):] if mod.startswith("micro3d.") else mod, t.__qualname__)


def must_change(obj):
    """Обязан ли элемент стека `obj` изменить геометрию (контракт `NO_EFFECT` его записи реестра)."""
    rec = OPERATIONS.get(op_key(obj))
    return rec is not None and "NO_EFFECT" in rec["sense"]
