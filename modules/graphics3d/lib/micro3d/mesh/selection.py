# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.selection — выделение элементов PolyMesh (вынесено из mesh.geometry: модуль > 2000 строк)."""
from ..core.errors import MalformedError
from ..core.limits import Homeostasis
from .geometry import PolyMesh


# ─────────────────────────────────────────────────────────────────────────────
# SELECTION (P4.1): выделение элементов PolyMesh для операций моделинга.
#
# Selection — это СОСТОЯНИЕ (§8 канона: существительное «лежащее»), а НЕ процесс.
# Существа/гормонов у него НЕТ — он просто хранит, ЧТО выделено. Гормоны живут у
# ОПЕРАЦИЙ (P4.3) и мутирующих атомов (P4.2), которые процессы.
#
# Держит: тип элементов (грани/рёбра/вершины) + множество их индексов + ссылку на
# PolyMesh (доступ к half-edge для будущего анализа). Здесь — только каркас: хранение
# множества и операции над ним. Аналитика (connected_components, boundary_loops,
# shared_vertices) и навигация по сетке (grow/shrink/ring/loop) — НЕ здесь, рождаются
# на P5 из реальных нужд bevel (решение Дмитрия: дом заводим сразу, заселяем по нужде).
#
# Индексы адресуют ПОЗИЦИИ в массивах half-edge. Мутация геометрии их сдвигает →
# Selection на СТАРОМ меше протухает. Переживание мутации — контракт ОПЕРАЦИЙ (они
# возвращают новый Selection на результате), не забота самого Selection (P4.3).
# ─────────────────────────────────────────────────────────────────────────────

# виды элементов выделения
SEL_FACES = "faces"


SEL_EDGES = "edges"


SEL_VERTICES = "vertices"


_SEL_KINDS = frozenset((SEL_FACES, SEL_EDGES, SEL_VERTICES))


class Selection:
    """
    Выделение элементов PolyMesh (грани / рёбра / вершины) — вход для операций.
    Состояние, не процесс: гормонов не имеет (§8). Множество индексов + тип + меш.

    Рёбра адресуются индексом ПОЛУРЕБРА (his): ребро — это пара близнецов, но для
    выделения храним по одному представителю (полуребро). Грани/вершины — прямыми
    индексами f / v.
    """
    __slots__ = ("kind", "indices", "poly")

    def __init__(self, poly, kind, indices=None):
        if not isinstance(poly, PolyMesh):
            raise MalformedError("Selection: needs a PolyMesh")
        if kind not in _SEL_KINDS:
            raise MalformedError("Selection: type %r is not one of %s" % (kind, sorted(_SEL_KINDS)))
        self.poly = poly
        self.kind = kind
        self.indices = set(indices) if indices is not None else set()
        self._validate_range()

    def _validate_range(self):
        """Все индексы в допустимом диапазоне для своего типа."""
        p = self.poly
        if self.kind == SEL_FACES:
            hi = p.face_count
        elif self.kind == SEL_VERTICES:
            hi = p.vertex_count
        else:                                   # рёбра адресуются полурёбрами
            hi = len(p.he_vertex)
        for i in self.indices:
            if not (0 <= i < hi):
                raise MalformedError("Selection: index %d out of range [0,%d)" % (i, hi))

    # ——— множество: базовые операции (состояние, без гормонов) ————————————————
    def add(self, index):
        self.indices.add(index); self._validate_range(); return self

    def remove(self, index):
        self.indices.discard(index); return self

    def contains(self, index):
        return index in self.indices

    def clear(self):
        self.indices.clear(); return self

    def copy(self):
        s = Selection(self.poly, self.kind)
        s.indices = set(self.indices)
        return s

    def __len__(self):
        return len(self.indices)

    def __iter__(self):
        return iter(self.indices)

    def __contains__(self, index):
        return index in self.indices

    def __repr__(self):
        return "Selection(%s, %d items)" % (self.kind, len(self.indices))

    # ——— удобные конструкторы ————————————————————————————————————————————————
    @staticmethod
    def faces(poly, indices):
        return Selection(poly, SEL_FACES, indices)

    @staticmethod
    def edges(poly, indices):
        return Selection(poly, SEL_EDGES, indices)

    @staticmethod
    def vertices(poly, indices):
        return Selection(poly, SEL_VERTICES, indices)

    @staticmethod
    def all_faces(poly):
        return Selection(poly, SEL_FACES, range(poly.face_count))

    @staticmethod
    def all_vertices(poly):
        return Selection(poly, SEL_VERTICES, range(poly.vertex_count))

    # ——— АНАЛИТИКА для операций (P5.1): топологические запросы к выделению ————————
    # Selection — состояние, но АКТ анализа — процесс (обход half-edge стоит работы),
    # поэтому методы принимают существо h (по умолчанию своё, как provide). Рождены
    # из нужд bevel (решение Дмитрия «B»: дом анализа один, заселяем по потребности).

    def edge_endpoints(self, he):
        """Две вершины ребра, представленного полуребром he: (из, в)."""
        p = self.poly
        return p.he_vertex[he], p.he_vertex[p.he_next[he]]

    def _edge_key(self, he):
        """Канонический ключ ребра (пара близнецов → один ключ): (min,max) вершин."""
        a, b = self.edge_endpoints(he)
        return (a, b) if a < b else (b, a)

    def shared_vertices(self, h=None):
        """
        Для выделения РЁБЕР: словарь {вершина: [полурёбра выделения, её касающиеся]}
        по вершинам, где сходятся 2+ ВЫДЕЛЕННЫХ ребра. Это места угловых стыков фасок
        (bevel ставит там треугольную/n-gon грань — данные из Макса: аккуратный
        треугольник в общем углу двух смежных рёбер).
        """
        if self.kind != SEL_EDGES:
            raise MalformedError("shared_vertices: needs an edge selection")
        if h is None:
            h = Homeostasis()
        h.stress()
        h.stress_amount(len(self.indices) / 256.0)
        touch = {}                              # вершина -> список полурёбер выделения
        seen_edge = set()
        for he in self.indices:
            key = self._edge_key(he)
            if key in seen_edge:                # ребро уже учтено (близнец в выделении)
                continue
            seen_edge.add(key)
            a, b = self.edge_endpoints(he)
            touch.setdefault(a, []).append(he)
            touch.setdefault(b, []).append(he)
        # оставляем только вершины со стыком (2+ выделенных ребра)
        return {v: hes for v, hes in touch.items() if len(hes) >= 2}

    def edge_faces(self, he):
        """Грани, примыкающие к ребру (he и его близнец). Открытый край → одна грань."""
        p = self.poly
        faces = [p.he_face[he]]
        tw = p.he_twin[he]
        if tw != -1:
            faces.append(p.he_face[tw])
        return faces

    def vertex_outgoing(self, v, h=None):
        """
        Все полурёбра, ВЫХОДЯЩИЕ из вершины v (обход веера вокруг неё). Через twin.next
        (§3.4). Работает и на открытом крае (обрыв веера → добираем прочёсыванием).
        """
        if h is None:
            h = Homeostasis()
        h.stress()
        p = self.poly
        hv = p.he_vertex; hn = p.he_next; ht = p.he_twin
        start = p.v_half[v]
        if start == -1:
            return []
        out = [start]
        e = start
        # веер вперёд: e -> twin -> next даёт следующее исходящее из v
        guard = 0
        while True:
            tw = ht[e]
            if tw == -1:
                break                           # уткнулись в открытый край
            e = hn[tw]
            if e == start or e in out:
                break
            out.append(e)
            guard += 1
            if guard > len(hv):
                break
        return out
