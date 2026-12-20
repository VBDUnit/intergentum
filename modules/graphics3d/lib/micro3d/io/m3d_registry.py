# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.m3d_registry — реестр сохраняемых классов `.m3d` (АРХ_IO §2): стабильное ИМЯ в файле → класс.
Тип из файла ищется только здесь (не путём импорта): неизвестное имя — отказ. Имя — имя класса;
переименование класса = миграция в читателе (имя в файле — контракт). Наблюдатель
`tests/test_m3d.py` держит полноту: каждый класс сцены, материалов, фич и модификаторов — здесь
или записан с причиной."""
from ..cad.features import (ALL, EXCEPT, ONLY, AxisFeature, Boolean, Chamfer, Extrude, Hole,
                                  PlaneFeature, PointFeature, Revolve, SketchFeature, ToBody, ToPoly)
from ..cad.imported import ImportedSolid
from ..brep.topology import BRep
from ..cad.implicit import RegionFeature, RegionBoundary
from ..cad.select import edges, faces
from ..cad.sketch2d import Arc2, Circle2, Seg2
from ..core.limits import Representation
from ..image.font import FontLibrary
from ..image.model import Image
from ..materials.environment import Background, Environment
from ..materials.graph import (Add, Attr, Component, Const, DielectricNode, DiffuseNode, GGXNode,
                                     LayerNode, Lerp, MediumNode, MixNode, Mul, NormalMap,
                                     StandardStackNode, Tex)
from ..materials.mapping import (BoxMap, CylindricalMap, DirectionMap, FieldMap, PlanarMap,
                                       ScreenMap, SphericalMap, UVMap, XYZMap)
from ..materials.material import (DEFAULT_MATERIAL, GlassMaterial, Material, MatteShadowMaterial,
                                        MultiMaterial, StandardMaterial)
from ..materials.texture import (BitmapTexture, Checker, CheckerTexture, ColorTexture, Gradient,
                                       ImageTexture, Noise, NoiseTexture)
from ..materials.lightbox import DefaultLightboxTexture
from ..mesh.geometry import Mesh, PolyMesh
from ..mesh.sets import LineSet, PointSet
from ..mesh.table import PropertyTable
from ..scene.cad_object import CADBody
from ..scene.cameras import FisheyeCamera, OrthographicCamera, PanoramaCamera, PerspectiveCamera
from ..scene.entity import Empty, LookAtConstraint
from ..scene.lights import AreaLight, DirectionalLight, PointLight, SkyLight, SpotLight
from ..scene.modifiers import AutoSmooth, BevelModifier, Bend, ModifiedObject, Taper, Twist
from ..scene.multi import MultiObject
from ..scene.primitives.basic import Box, Plane, Pyramid, TorusKnot
from ..scene.primitives.hedra import Hedra
from ..scene.primitives.logo import Logo
from ..scene.primitives.revolve import Cistern, Cone, Cylinder, Sphere, Spindle, Torus, Tube
from ..scene.primitives.teapot import Teapot
from ..scene.primitives.text import Text
from ..scene.spline import Shape, Spline, SplineVertex

_LIST = (
    # геометрия
    Mesh, PolyMesh, PointSet, LineSet, PropertyTable,
    Box, Plane, Pyramid, TorusKnot, Hedra, Logo, Cistern, Cone, Cylinder, Sphere, Spindle, Torus, Tube,
    Teapot, Text, SplineVertex, Spline, Shape, MultiObject, ModifiedObject, CADBody, Empty,
    # стеки
    AutoSmooth, BevelModifier, Bend, Taper, Twist,
    PointFeature, AxisFeature, PlaneFeature, SketchFeature, Extrude, Revolve, Hole, Chamfer, Boolean, ImportedSolid,
    RegionFeature, RegionBoundary,
    ToPoly, ToBody, ALL, ONLY, EXCEPT, faces, edges, Seg2, Arc2, Circle2,
    # камеры, лампы, связи
    PerspectiveCamera, OrthographicCamera, PanoramaCamera, FisheyeCamera,
    PointLight, SpotLight, DirectionalLight, AreaLight, SkyLight, LookAtConstraint,
    # материалы, текстуры, граф, окружение
    Material, StandardMaterial, GlassMaterial, MatteShadowMaterial, MultiMaterial,
    Checker, Noise, Gradient, ColorTexture, CheckerTexture, NoiseTexture, ImageTexture, BitmapTexture,
    DefaultLightboxTexture, Image, Const, Attr, Tex, NormalMap, Component, Lerp, Mul, Add, DiffuseNode, GGXNode, MixNode,
    LayerNode, StandardStackNode, DielectricNode, MediumNode,
    UVMap, XYZMap, PlanarMap, BoxMap, CylindricalMap, SphericalMap, FieldMap, ScreenMap, DirectionMap,
    Environment, Background, FontLibrary,
)

#: имя в файле → класс
CLASSES = {c.__name__: c for c in _LIST}
#: класс → имя в файле
NAME_OF = {c: n for n, c in CLASSES.items()}
# Direct boundary records use a value codec, not the topology constructors.
VALUE_CODECS = {BRep: RegionBoundary}
#: общие объекты-константы библиотеки: тождество переживает круг
CONSTANTS = {"DEFAULT_MATERIAL": DEFAULT_MATERIAL}
#: перечисления, которые встречаются значениями
ENUMS = {"Representation": Representation}
