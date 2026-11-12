# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.faceid — локальная идентичность граней геометрии (АРХ_РЕНДЕР_МАТЕРИАЛЫ §23.2, ТЗ_ТЕКСТ_И_ИМЕНА И2).

Колонка `debug_id` таблицы граней — ЛОКАЛЬНАЯ (внутри геометрии); кадр солит её узлом. Нет колонки —
id грани = её номер. Конструкторы умолчаний не выдумывают: колонка материализуется в точках
рождения (строитель, перенос, рабочая копия операции), иначе пересобравшая грани операция была бы
неотличима от несущей. Модуль ниже `mesh.geometry`: работает с любым объектом, у которого есть
`faces` (PropertyTable).
"""
import array as _array

from ..core.ident import frame_face_id, stable_id
from ..core.palette import color_name, id_color


#: колонка родословной: локальный id родителя у грани, отделившейся при операции (0 — нет)
BORN_FROM = "born_from"


def face_ids(geom):
    """Локальные id граней: колонка `debug_id` или номера граней (то же умолчание, что у кадра)."""
    c = geom.faces.column("debug_id")
    return c[1] if c is not None else _array.array("q", range(len(geom.faces)))


def tags_of_name(name):
    """Теги происхождения из имени грани (АРХ_РЕНДЕР §14.1): «a.x|b.y» → [a.x, b.y]. Повтор имени
    («болты.wall#1», UniqueNames) — те же теги; имя-заглушка без тегов («plane#3», «узел#5») —
    пусто: тег всегда «операция.роль» (с точкой)."""
    if not isinstance(name, str) or not name:
        return []
    head, _sep, tail = name.rpartition("#")
    base = head if _sep and tail.isdigit() else name
    parts = base.split("|")
    return parts if all("." in p for p in parts) else []


def face_color_id(salt, local_id):
    """id палитры грани (ТЗ_ДИАГНОСТИКА Д4): соль узла `salt` (`Node.color_salt`, постоянная) и
    локальный id. 0 — «без узла» (CAD-текст тела вне сцены): прежняя формула, id = локальный."""
    return local_id if not salt else stable_id("цвет:%d#%d" % (salt, local_id))   # data: cyrillic (зерно палитры — смена меняет цвета)


def face_info(faces, f, node_name, salt=0):
    """Сведения о грани `f` таблицы граней `faces` узла с уникальным (в кадре) именем `node_name`:
    локальный и кадровый id, имя, вид поверхности, теги, цвет палитры и его название.

    ОДНО определение для манифеста кадра (`render.ids`) и событий дельты (`scene.names`) — закон
    когерентности (АРХ_ДИАГНОСТИКА §1): текст операции и картинка не могут разойтись, потому что
    считаются одной функцией. Явные колонки (`name`, `surface`, `debug_color`) выигрывают; без
    колонки `debug_id` локальный id = номер грани; палитра — от соли узла и локального id (Д4).
    """
    has = f < len(faces)
    lid = faces.value(f, "debug_id") if has and "debug_id" in faces else f
    name = faces.value(f, "name") if has and "name" in faces else None
    if name is None:
        name = "%s#%d" % (node_name, f)
    tags = tags_of_name(name)
    surface = faces.value(f, "surface") if has and "surface" in faces else None
    col = (tuple(faces.value(f, "debug_color")) if has and "debug_color" in faces
           else id_color(face_color_id(salt, lid)))
    return {"name": name, "node": node_name, "face": f, "local_id": lid, "debug_id": frame_face_id(node_name, lid),
            "surface": surface, "tags": tags, "color": col, "color_name": color_name(col), "salt": salt}


def frame_node_id(node_name):
    """Id тела в КАДРЕ (уровень разметки «деталь»): по уникальному имени узла в кадре."""
    return stable_id("узел:%s" % node_name)   # data: cyrillic (зерно палитры — смена меняет цвета)


def node_color_id(node_name, salt=0):
    """id палитры тела: по постоянной соли узла (Д4); вне сцены (соль 0) — по имени узла."""
    return stable_id("цвет узла:%d" % salt if salt else "цвет узла:%s" % node_name)   # data: cyrillic (зерно палитры — смена меняет цвета)


#: вид начинки → слово отчёта (АРХ_МЕРЫ_И_СМЫСЛ §3а); генераторы — именем класса
_KIND_WORDS = {"CADBody": "CAD", "PolyMesh": "poly", "Mesh": "mesh", "MultiObject": "multi"}


def node_kind(payload, closed):
    """Существительное тела в тексте (АРХ_МЕРЫ_И_СМЫСЛ §3а, решение Дмитрия 11.11): вид начинки и
    замкнутость — `CAD body`, `poly body` / `poly object`, `mesh body` / `mesh object`, генератор именем
    класса (`Box body`), стек модификаторов — по базе, `lines`, `points`."""
    seen = 0
    while hasattr(payload, "stack") and hasattr(payload, "base") and type(payload).__name__ != "CADBody" and seen < 64:
        payload = payload.base                       # стек модификаторов — по базе (глубина — защита от кольца)
        seen += 1
    cls = type(payload).__name__
    if cls == "LineSet":
        return "lines"
    if cls == "PointSet":
        return "points"
    word = _KIND_WORDS.get(cls, cls)
    return "%s %s" % (word, "body" if closed or cls == "CADBody" else "object")


def node_info(node_name, salt=0, kind=None):
    """Сведения о ТЕЛЕ (узле с геометрией) — как `face_info` для грани: ОДНО определение для манифеста кадра
    уровня «деталь» (`render.elements`, `render.ids`) и для событий и находок (`scene.names`, `scene.check`)
    — закон когерентности для тел. `kind` — существительное (`node_kind`)."""
    col = id_color(node_color_id(node_name, salt))
    return {"ref": "node", "node": node_name, "frame_id": frame_node_id(node_name), "salt": salt,
            "color": col, "color_name": color_name(col), "kind": kind}


def ensure_face_ids(geom):
    """Материализовать колонку `debug_id` (номерами граней), если её нет. → geom."""
    faces = geom.faces
    if "debug_id" not in faces:
        faces.add("debug_id", _array.array("q", range(len(faces))))
    return geom


def child_face_id(parent, k):
    """Id k-го нового потомка грани `parent` (детерминированно: та же операция — те же id)."""
    return stable_id("%d>%d" % (parent, k))


def salted_face_id(salt, fid):
    """Id грани из части-источника `salt` ≥ 1 (тело контейнера, второй операнд булеана)."""
    return stable_id("%s:%d" % (salt, fid))


def _split_lineage(table, rows):
    """Строки таблицы, взятые с одного источника несколько раз (грань распалась): первая
    сохраняет id, прочие — `child_face_id` и `born_from` = id родителя (АРХ §23.4 п.2)."""
    ids = table.column("debug_id")[1]
    seen = {}
    born = _array.array("q", bytes(8 * len(rows)))
    hit = False
    for i, r in enumerate(rows):
        k = seen.get(r)
        if k is None:
            seen[r] = 1
            continue
        seen[r] = k + 1
        parent = ids[i]
        ids[i] = child_face_id(parent, k)
        born[i] = parent
        hit = True
    if hit or BORN_FROM in table:
        old = table.column(BORN_FROM)
        if old is not None:
            for i in range(len(rows)):
                if not born[i]:
                    born[i] = old[1][i]
        table.add(BORN_FROM, born)


