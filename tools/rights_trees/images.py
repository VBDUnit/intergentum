#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав ролей модуля изображений (`modules/images/.roles/viewer.md`, `operator.md`): шаблоны деревьев
ограничений один раз, числа — из таблицы потолков модуля `modules/images/limits.py` (та же таблица, по которой тела тулов
отказывают текстом), затем тул за тулом — дерево на каждый аргумент (решение владельца 02.11 «безобидных аргументов не
бывает»). Вывод вставляется в шапку роли целиком, секцией `tools:`, без ручной правки.

    python tools/rights_trees/images.py            — переписать секцию `tools:` обеих ролей
    python tools/rights_trees/images.py --check    — только сравнить (код 1, если роль разошлась с генератором)
    python tools/rights_trees/images.py --print R  — напечатать секцию роли R (viewer | operator)

Утверждения — только из живой системы: ядро (`kernel/rules/builtin/*.py`) и модуль изображений
(`modules/images/assertions/image.py`); чужих модулей права картинок не касаются. Синхронные узлы — первыми,
асинхронные (`image.measure`, `image.frame_count_in_range`: дочитывают тело) — последними.

Оснастка разработки: в систему не входит."""
import argparse
import os
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from modules.images import limits as L  # noqa: E402
from modules.images.parse import NAMED_COLORS  # noqa: E402

ROLES_DIR = os.path.join(ROOT, 'modules', 'images', '.roles')
ROLES = ('viewer', 'operator')


def ind(text, n):
    return textwrap.indent(textwrap.dedent(text).strip('\n'), ' ' * n)


def item(tree, n):
    """Дерево элементом YAML-списка с отступом `n` (первая строка — после `- `)."""
    return ind(tree, n).lstrip()


def _num(value):
    return str(int(value)) if float(value).is_integer() else str(value)


# --- шаблоны: части ---

def parts_at_most(seps, n):
    """Не больше `n` частей при разбиении по разделителям `seps`."""
    return f'''assert: bool.not
inner:
  assert: str.split_at_least_n
  separators: {seps}
  n: {n + 1}
  inner:
    assert: any.is_provided'''


def parts_at_least(seps, n):
    return f'''assert: str.split_at_least_n
separators: {seps}
n: {n}
inner:
  assert: any.is_provided'''


def nums(k, n, a, b):
    """Чисел в строке от `k` до `n`, каждое от `a` до `b`."""
    return f'''assert: str.numbers_as_list
inner:
  assert: bool.all
  inners:
    - assert: list.size_in_range
      min: {k}
      max: {n}
    - assert: list.each
      inner:
        assert: num.in_range
        min: {_num(a)}
        max: {_num(b)}'''


def optional(key, tree):
    """Ключ словаря необязателен, а если есть — для его значения верно `tree`."""
    return f'''assert: bool.at_least_n
n: 1
inners:
  - assert: bool.not
    inner:
      assert: dict.has_key
      key: {key}
  - assert: dict.value_asserts
    key: {key}
    inner:
      {item(tree, 6)}'''


# --- шаблоны: значения ---

FLAG = '''assert: str.value_in
values: ["true", "false"]
case_sensitive: false'''


def INT(a, b):
    """Целое: длина, только цифры (отсекает `inf`, `nan`, `1e400`, `+`, `_`, юникодные цифры), потом смысл."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 1
    max: {len(str(b)) + 1}
  - assert: str.chars_only_from
    chars: "0123456789"
  - assert: str.as_number
    inner:
      assert: num.in_range
      min: {_num(a)}
      max: {_num(b)}'''


def DEC(a, b, length=12):
    """Дробное: длина, цифры и точка (минус — если диапазон его допускает), конечное число в диапазоне."""
    chars = '0123456789.' + ('-' if a < 0 else '')
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 1
    max: {length}
  - assert: str.chars_only_from
    chars: "{chars}"
  - assert: str.as_number
    inner:
      assert: num.is_finite_in_range
      min: {_num(a)}
      max: {_num(b)}'''


def VALUES(*values, case_sensitive=True):
    tail = '' if case_sensitive else '\ncase_sensitive: false'
    return f'''assert: str.value_in
values: [{", ".join(values)}]{tail}'''


def TEXT(a, b, nonblank=False):
    if not nonblank:
        return f'''assert: str.length_in_range
min: {a}
max: {b}'''
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: {a}
    max: {b}
  - assert: bool.not
    inner:
      assert: str.chars_only_from
      chars: " \\t\\n\\r"'''


NAMES = ', '.join(NAMED_COLORS)


def C_NAME(alpha=True):
    extra = '"transparent", "none", ' if alpha else ''
    return f'''assert: str.value_in
values: [{extra}{NAMES}]
case_sensitive: false'''


def C_HEX(alpha=True):
    lens = ((4, 5), (7, 7), (9, 9)) if alpha else ((4, 4), (7, 7))
    lens_tree = '\n'.join(f'''      - assert: str.length_in_range
        min: {a}
        max: {b}''' for a, b in lens)
    return f'''assert: bool.all
inners:
  - assert: str.starts_with
    prefix: "#"
  - {item(parts_at_most('["#"]', 2), 4)}
  - assert: str.chars_only_from
    chars: "#0123456789abcdef"
    case_sensitive: false
  - assert: bool.at_least_n
    n: 1
    inners:
{lens_tree}'''


def C_RGB(alpha=True):
    """`rgb(r,g,b)` / `rgba(r,g,b,a)` из цифр: ровно по одной скобке, частей через запятую — по числу каналов."""
    if alpha:
        prefix = '''assert: bool.at_least_n
n: 1
inners:
  - assert: str.starts_with
    prefix: "rgb("
    case_sensitive: false
  - assert: str.starts_with
    prefix: "rgba("
    case_sensitive: false'''
        chars, k, n = 'rgba()0123456789.,% ', 3, 4
    else:
        prefix = '''assert: str.starts_with
prefix: "rgb("
case_sensitive: false'''
        chars, k, n = 'rgb()0123456789.,% ', 3, 3
    channels = f'''assert: bool.all
inners:
  - {item(parts_at_least('[","]', k), 4)}
  - {item(parts_at_most('[","]', n), 4)}
  - assert: str.split_each
    separators: [","]
    inner:
      assert: str.norm.trimmed
      inner:
        assert: bool.all
        inners:
          - assert: str.length_in_range
            min: 1
            max: 6
          - assert: str.chars_only_from
            chars: "0123456789.%"
  - {item(nums(k, n, 0, 255), 4)}'''
    return f'''assert: bool.all
inners:
  - {item(prefix, 4)}
  - assert: str.ends_with
    suffix: ")"
  - assert: str.chars_only_from
    chars: "{chars}"
    case_sensitive: false
  - {item(parts_at_most('["("]', 2), 4)}
  - {item(parts_at_most('[")"]', 2), 4)}
  - assert: str.slice_between
    start_marker: "("
    end_marker: ")"
    inner:
      {item(channels, 6)}'''


def COLOR(alpha=True):
    """ЦВ — цвет (`parse.color`): имя, `#hex`, `rgb()`/`rgba()`; без прозрачности (ЦВ3) — там, где тело её отбрасывает."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 3
    max: 32
  - assert: bool.at_least_n
    n: 1
    inners:
      - {item(C_NAME(alpha), 8)}
      - {item(C_HEX(alpha), 8)}
      - {item(C_RGB(alpha), 8)}'''


def PAINT():
    """ЗЛ — заливка (`parse.paint`): цвет или градиент `вид:c1,c2,…` из 2..16 имён или `#hex` (тело режет цвета по
    запятой — `rgb(…)` внутри градиента не работает никогда)."""
    count = L.GRADIENT_COLORS
    grad = f'''assert: bool.all
inners:
  - assert: str.prefix_until_in
    marker: ":"
    values: [linear, radial, conic, corner]
    case_sensitive: false
  - {item(parts_at_most('[":"]', 2), 4)}
  - assert: str.split_nth_asserts
    separators: [":"]
    n: 2
    inner:
      assert: bool.all
      inners:
        - {item(parts_at_least('[","]', 2), 10)}
        - {item(parts_at_most('[","]', count), 10)}
        - assert: str.split_each
          separators: [","]
          inner:
            assert: str.norm.trimmed
            inner:
              assert: bool.at_least_n
              n: 1
              inners:
                - {item(C_NAME(True), 18)}
                - {item(C_HEX(True), 18)}'''
    return f'''assert: bool.at_least_n
n: 1
inners:
  - {item(COLOR(True), 4)}
  - assert: bool.all
    inners:
      - assert: str.length_in_range
        min: 10
        max: {10 + count * 13}
      - {item(grad, 8)}'''


def RECT_PARTS(side):
    return f'''- assert: str.chars_only_from
  chars: "0123456789x+"
- {item(parts_at_least('["x"]', 2), 2)}
- {item(parts_at_most('["x"]', 2), 2)}
- {item(parts_at_most('["+"]', 3), 2)}
- assert: str.split_nth_asserts
  separators: ["+"]
  n: 1
  inner:
    {item(nums(2, 2, 1, side), 4)}
- {item(nums(2, 4, 0, side), 2)}'''


def RECT(side=L.SIDE_IN):
    """ПР — прямоугольник `WxH+X+Y`: цифры, одно `x`, не больше двух `+`; ширина и высота от 1."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 3
    max: {4 * len(str(side)) + 3}
{ind(RECT_PARTS(side), 2)}'''


def RECTS(count=L.RECTS, side=L.SIDE_IN, scale=L.CROP_SCALE):
    """ПРС — до `count` прямоугольников через `;` или перевод строки, у каждого необязательное `@k`."""
    one = f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 3
    max: 32
  - {item(parts_at_most('["@"]', 2), 4)}
  - assert: str.split_nth_asserts
    separators: ["@"]
    n: 1
    inner:
      assert: bool.all
      inners:
{ind(RECT_PARTS(side), 8)}
  - assert: bool.at_least_n
    n: 1
    inners:
      - assert: str.contains_none_of_chars
        chars: "@"
      - assert: str.split_nth_asserts
        separators: ["@"]
        n: 2
        inner:
          assert: bool.all
          inners:
            - assert: str.chars_only_from
              chars: "0123456789.x"
            - {item(nums(1, 1, scale[0], scale[1]), 14)}'''
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 3
    max: {count * 33}
  - {item(parts_at_most('[";", "\\n"]', count), 4)}
  - assert: str.split_at_least_n
    separators: [";", "\\n"]
    n: 1
    inner:
      assert: str.norm.trimmed
      inner:
        assert: str.length_in_range
        min: 1
        max: 32
  - assert: str.split_each
    separators: [";", "\\n"]
    inner:
      assert: str.norm.trimmed
      inner:
        assert: bool.at_least_n
        n: 1
        inners:
          - assert: str.length_in_range
            min: 0
            max: 0
          - {item(one, 12)}'''


def NUMLIST(k, n, a, b, length, frac=True):
    """ПЧ — плоский список чисел через запятую или пробел; без `.` — там, где тело усекает до целого."""
    chars = '0123456789' + ('.' if frac else '') + ('-' if a < 0 else '') + ', ;'
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: {2 * k - 1}
    max: {length}
  - assert: str.chars_only_from
    chars: "{chars}"
  - {item(nums(k, n, a, b), 4)}'''


def POINTS(count, a, b, length):
    """ПТ — точки `x,y; x,y; …`: не больше `count` частей через `;`, в каждой непустой — ровно два числа."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 3
    max: {length}
  - assert: str.chars_only_from
    chars: "0123456789., ;"
  - {item(parts_at_most('[";"]', count), 4)}
  - {item(nums(2, 2 * count, a, b), 4)}
  - assert: str.split_each
    separators: [";"]
    inner:
      assert: bool.at_least_n
      n: 1
      inners:
        - assert: str.chars_only_from
          chars: " "
        - {item(nums(2, 2, a, b), 10)}'''


def SIZE(side, pct=L.PERCENT):
    """РЗ — размер в формах ImageMagick: `N%` или `WxH` с одним `x`, числами от 1 и не больше одного флага в конце."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 2
    max: {2 * len(str(side)) + 2}
  - assert: bool.at_least_n
    n: 1
    inners:
      - assert: bool.all
        inners:
          - assert: str.chars_only_from
            chars: "0123456789%"
          - assert: str.ends_with
            suffix: "%"
          - {item(parts_at_most('["%"]', 2), 12)}
          - {item(nums(1, 1, 1, pct), 12)}
      - assert: bool.all
        inners:
          - assert: str.chars_only_from
            chars: "0123456789x!<>^"
          - {item(parts_at_least('["x"]', 2), 12)}
          - {item(parts_at_most('["x"]', 2), 12)}
          - {item(parts_at_most('["!", "<", ">", "^"]', 2), 12)}
          - assert: bool.at_least_n
            n: 1
            inners:
              - assert: str.chars_only_from
                chars: "0123456789x"
              - assert: str.ends_with
                suffix: "!"
              - assert: str.ends_with
                suffix: "<"
              - assert: str.ends_with
                suffix: ">"
              - assert: str.ends_with
                suffix: "^"
          - {item(nums(1, 2, 1, side), 12)}'''


def VSIZE(side=L.SIDE_OUT):
    """РВ — размер растеризации вектора: `WxH`, `Wx`, `xH`."""
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 2
    max: {2 * len(str(side)) + 1}
  - assert: str.chars_only_from
    chars: "0123456789x"
  - {item(parts_at_least('["x"]', 2), 4)}
  - {item(parts_at_most('["x"]', 2), 4)}
  - {item(nums(1, 2, 1, side), 4)}'''


# --- вложения: один узел ядра `chunk.each_asserts` (одно вложение и набор — одной формой) ---

def RASTER_ONE(side, frames, min_side=1):
    """Растровый чанк: размер, растр по байтам, стороны по шапке (`image.measure` дочитывает тело, если шапка длиннее
    первых килобайт — jpeg с длинным EXIF), кадры — проходом по файлу."""
    return f'''assert: bool.all
inners:
  - assert: chunk.is_binary_with_size_in_range
    min: 1
    max: {L.BYTES_IN}
  - assert: image.is_raster
  - assert: image.measure
    measure_name: width
    inner:
      assert: num.in_range
      min: {min_side}
      max: {side}
  - assert: image.measure
    measure_name: height
    inner:
      assert: num.in_range
      min: {min_side}
      max: {side}
  - assert: image.frame_count_in_range
    min: 1
    max: {frames}'''


def RASTER(side=L.SIDE_IN, frames=L.FRAMES_IN, min_side=1):
    """КР — ровно одно растровое вложение (тело берёт `single()`)."""
    return f'''assert: chunk.each_asserts
min: 1
max: 1
inner:
  {item(RASTER_ONE(side, frames, min_side), 2)}'''


INFO = f'''assert: chunk.each_asserts
min: 1
max: 1
inner:
  assert: bool.all
  inners:
    - assert: chunk.is_binary_with_size_in_range
      min: 1
      max: {L.BYTES_IN}
    - assert: image.is_content
    - assert: bool.at_least_n
      n: 1
      inners:
        - assert: image.is_raster
        - assert: chunk.size_in_range
          min: 1
          max: {L.BYTES_VECTOR}'''

VECTOR = f'''assert: chunk.each_asserts
min: 1
max: 1
inner:
  assert: bool.all
  inners:
    - assert: chunk.is_binary_with_size_in_range
      min: 1
      max: {L.BYTES_VECTOR}
    - assert: image.is_vector'''


#: СВ — svg текстом (`image_render_vector`, аргумент `svg`): длина от `<svg/>` (6 знаков) до `L.SVG_TEXT` — довод
#: потолка в `limits.py` (длиннее одного ответа модели svg не пишет, это уже вставленная выгрузка); корень — элемент svg
#: (тело распознаёт его по шапке: `<svg` или `<префикс:svg`). Остальной разбор — дело декодера в воркере.
SVG_TEXT = f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 6
    max: {L.SVG_TEXT}
  - assert: bool.at_least_n
    n: 1
    inners:
      - assert: str.contains
        fragment: "<svg"
        case_sensitive: false
      - assert: str.contains
        fragment: ":svg"
        case_sensitive: false'''

#: СТ — сторона пустого холста (`image_create_canvas`): целое из цифр 1..`L.SIDE_OUT` — та же сторона результата, которую
#: задаёт агент (печать A3 при 300 dpi с запасом).
CANVAS_SIDE = INT(1, L.SIDE_OUT)


def FRAMES():
    """ЧК — кадры анимации: одна анимация (перевыпуск с другой длительностью) или 2..n неподвижных картинок; смесь
    анимаций отвергается — сложить их кадры правом нельзя (нет утверждения «сумма кадров»), а тело держит все кадры в
    памяти одновременно."""
    n, side = L.FRAMES_ANIMATE, L.SIDE_ANIMATE
    return f'''assert: bool.at_least_n
n: 1
inners:
  - assert: chunk.each_asserts
    min: 1
    max: 1
    inner:
      {item(RASTER_ONE(side, n), 6)}
  - assert: chunk.each_asserts
    min: 2
    max: {n}
    inner:
      {item(RASTER_ONE(side, 1), 6)}'''


IMAGES_OUT = f'''assert: chunk.each_asserts
min: 1
max: 16
inner:
  assert: bool.all
  inners:
    - assert: chunk.is_binary_with_size_in_range
      min: 1
      max: {L.BYTES_IN}
    - assert: image.is_content'''


# --- фигуры: число значений `xy` и вид заливки зависят от `type` (`uses: [type]`, корень — словарь) ---

def _by_type(types, inner):
    return f'''assert: bool.all
inners:
  - assert: dict.value_asserts
    key: type
    inner:
      assert: str.value_in
      values: [{", ".join(types)}]
  - assert: dict.value_asserts
    key: value
    inner:
      {item(inner, 6)}'''


def SHAPE_XY():
    def count(k, n):
        return f'''assert: str.numbers_as_list
inner:
  assert: list.size_in_range
  min: {k}
  max: {n}'''
    most = 2 * L.VERTICES
    return f'''assert: bool.all
inners:
  - assert: dict.value_asserts
    key: value
    inner:
      {item(NUMLIST(4, most, -L.COORD, L.COORD, 16 * most), 6)}
  - assert: bool.at_least_n
    n: 1
    inners:
      - {item(_by_type(['rectangle', 'ellipse'], count(4, 4)), 8)}
      - {item(_by_type(['arc'], count(6, 6)), 8)}
      - {item(_by_type(['line'], count(4, most)), 8)}
      - {item(_by_type(['polygon'], count(6, most)), 8)}'''


def SHAPE_FILL():
    return f'''assert: bool.at_least_n
n: 1
inners:
  - {item(_by_type(['arc', 'line'], COLOR(True)), 4)}
  - {item(_by_type(['rectangle', 'ellipse', 'polygon'], PAINT()), 4)}'''


# --- описания графика и диаграммы: `str.as_yaml` ядра — проверяется разобранное значение, а не текст ---

LABEL = '''assert: bool.at_least_n
n: 1
inners:
  - assert: num.is_finite
  - assert: str.length_in_range
    min: 0
    max: 205'''


def _dict_keys(keys):
    return f'''assert: dict.each_key
inner:
  assert: str.value_in
  values: [{", ".join(keys)}]'''


def _list(a, b, each):
    return f'''assert: bool.all
inners:
  - assert: list.size_in_range
    min: {a}
    max: {b}
  - assert: list.each
    inner:
      {item(each, 6)}'''


def _integer(a, b):
    return f'''assert: bool.all
inners:
  - assert: num.is_integer
  - assert: num.in_range
    min: {a}
    max: {b}'''


def _font():
    return f'''assert: num.is_finite_in_range
min: {L.SPEC_FONT[0]}
max: {L.SPEC_FONT[1]}'''


def SPEC(fields, required):
    parsed = f'''assert: bool.all
inners:
  - assert: dict.has_key
    key: {required}
  - {item(_dict_keys(list(fields)), 4)}
''' + '\n'.join(f'  - {item(optional(key, tree), 4)}' for key, tree in fields.items())
    return f'''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 10
    max: {L.SPEC}
  - assert: str.as_yaml
    inner:
      {item(parsed, 6)}'''


SERIES = f'''assert: bool.all
inners:
  - {item(_dict_keys(['name', 'values']), 4)}
  - assert: dict.has_key
    key: values
  - {item(optional('name', LABEL), 4)}
  - assert: dict.value_asserts
    key: values
    inner:
      {item(_list(1, L.SPEC_VALUES, 'assert: num.is_finite'), 6)}'''

CHART = SPEC({
    'series': _list(1, L.SPEC_SERIES, SERIES),
    'type': VALUES('bar', 'line', 'scatter', 'pie', case_sensitive=False),
    'title': TEXT(0, 205),
    'x': _list(0, L.SPEC_VALUES, LABEL),
    'labels': _list(0, L.SPEC_VALUES, LABEL),
    'width_px': _integer(1, L.SIDE_OUT),
    'height_px': _integer(1, L.SIDE_OUT),
    'font_size': _font(),
    'background': COLOR(True),
}, 'series')

NODE = f'''assert: bool.at_least_n
n: 1
inners:
  - {item(LABEL, 4)}
  - assert: bool.all
    inners:
      - {item(_dict_keys(['id', 'label']), 8)}
      - assert: dict.value_asserts
        key: id
        inner:
          {item(LABEL, 10)}
      - {item(optional('label', LABEL), 8)}'''

EDGE = f'''assert: bool.all
inners:
  - {item(_dict_keys(['from', 'to', 'label']), 4)}
  - assert: dict.value_asserts
    key: from
    inner:
      {item(LABEL, 6)}
  - assert: dict.value_asserts
    key: to
    inner:
      {item(LABEL, 6)}
  - {item(optional('label', LABEL), 4)}'''

DIAGRAM = SPEC({
    'nodes': _list(1, L.SPEC_NODES, NODE),
    'edges': _list(0, L.SPEC_EDGES, EDGE),
    'direction': VALUES('TB', 'LR', case_sensitive=False),
    'font_size': _font(),
    'background': COLOR(True),
    'line_color': COLOR(True),
    'node_color': COLOR(True),
}, 'nodes')


# --- общие права ролей: вопросы вверх по лестнице (навык roles §5) и итог ---

VARIANTS = '''assert: bool.all
inners:
  - assert: str.length_in_range
    min: 1
    max: 1854
  - assert: str.split_each
    separators: ["\\n"]
    inner:
      assert: str.length_in_range
      min: 0
      max: 205
  - assert: bool.not
    inner:
      assert: str.split_at_least_n
      separators: ["\\n"]
      n: 10
      inner:
        assert: any.is_provided'''

LADDER = (
    ('get_alive_parent_id', {'agents': FLAG, 'tools': FLAG}),
    ('send_message', {'target_activity_id': 'assert: activity.is_ancestor_of_caller', 'text': TEXT(1, 19920),
                      'chunks': IMAGES_OUT, 'variants': VARIANTS}),
)
FINISH = ('finish_task', {'answer': TEXT(1, 92050)})


def geometry(out_side):
    """Права геометрии — общие у двух ролей; `out_side` — сторона результата, который задаёт агент."""
    return (
        ('image_info', {'image': INFO}),
        ('image_crop', {'image': RASTER(), 'rect': RECT()}),
        ('image_crop_multi', {'image': RASTER(), 'rects': RECTS()}),
        ('image_rotate', {'image': RASTER(), 'degrees': DEC(-L.DEGREES, L.DEGREES), 'background': COLOR(True)}),
        ('image_resize', {'image': RASTER(), 'size': SIZE(out_side), 'filter': VALUES('lanczos', 'box')}),
    )


#: Роль → [(тул, {аргумент: дерево | (дерево, uses)})] в порядке шапки.
RIGHTS = {
    'viewer': geometry(L.SIDE_OUT_VIEWER) + LADDER + (FINISH,),
    'operator': (
        ('image_info', {'image': INFO}),
        ('image_sample_colors', {'image': RASTER(), 'points': POINTS(L.POINTS, 0, L.SIDE_IN, 24 * L.POINTS),
                                 'absolute': FLAG}),
    ) + geometry(L.SIDE_OUT)[1:] + (
        ('image_adjust_color', {'image': RASTER(L.SIDE_SATURATE, L.FRAMES_SATURATE),
                                'brightness': DEC(*L.BRIGHTNESS), 'contrast': DEC(*L.CONTRAST),
                                'saturation': DEC(*L.SATURATION), 'temperature': DEC(*L.TEMPERATURE)}),
        ('image_curves', {'image': RASTER(), **{channel: POINTS(L.CURVE_POINTS, 0, 1, 24 * L.CURVE_POINTS)
                                                for channel in 'rgb'}}),
        ('image_draw_shape', {'image': RASTER(), 'type': VALUES('rectangle', 'ellipse', 'line', 'polygon', 'arc'),
                              'xy': (SHAPE_XY(), ('type',)), 'width': DEC(*L.LINE_WIDTH),
                              'fill': (SHAPE_FILL(), ('type',)), 'outline': COLOR(True)}),
        ('image_draw_text', {'image': RASTER(), 'xy': NUMLIST(2, 2, -L.COORD, L.COORD, 64),
                             'text': TEXT(1, L.TEXT_DRAW), 'fill': COLOR(True), 'size': DEC(*L.TEXT_SIZE),
                             'align': VALUES('left', 'center', 'right'),
                             'valign': VALUES('top', 'middle', 'baseline', 'bottom'),
                             'stroke_width': INT(0, L.STROKE_WIDTH), 'stroke_fill': COLOR(True), 'bg': COLOR(True),
                             'bg_pad': DEC(0, L.BG_PAD), 'bg_opacity': DEC(0, 1)}),
        ('image_watermark', {'image': RASTER(), 'mark': RASTER(L.MARK_SIDE[1], L.FRAMES_IN, L.MARK_SIDE[0]),
                             'text': TEXT(1, L.TEXT_MARK, nonblank=True), 'mode': VALUES('single', 'tile'),
                             'opacity': DEC(0, 1), 'color': COLOR(False), 'gap_x': INT(0, L.GAP),
                             'gap_y': INT(0, L.GAP), 'wobble': DEC(0, L.WOBBLE)}),
        ('image_caption', {'image': RASTER(), 'text': TEXT(1, L.TEXT_CAPTION), 'position': VALUES('bottom', 'top'),
                           'bg_color': COLOR(False), 'text_color': COLOR(False), 'wrap': FLAG}),
        ('image_paste', {'base': RASTER(), 'overlay': RASTER(), 'xy': NUMLIST(2, 2, -L.COORD, L.COORD, 64, False),
                         'mask': RASTER(), 'opacity': DEC(0, 1), 'src_rect': RECT()}),
        ('image_animate', {'frames': FRAMES(), 'direction': VALUES('forward', 'pingpong'), 'loop': INT(0, L.LOOP),
                           'duration': INT(*L.DURATION)}),
        ('image_frames', {'image': RASTER(L.SIDE_SPLIT, L.FRAMES_SPLIT)}),
        ('image_create_canvas', {'width': CANVAS_SIDE, 'height': CANVAS_SIDE, 'color': COLOR(True)}),
        ('image_render_vector', {'image': VECTOR, 'svg': SVG_TEXT, 'size': VSIZE(), 'antialias': FLAG,
                                 'aa_samples': INT(1, L.AA_SAMPLES)}),
        ('image_render_chart', {'spec': CHART}),
        ('image_render_diagram', {'spec': DIAGRAM}),
    ) + LADDER + (FINISH,),
}


def section(role):
    """Секция `tools:` шапки роли."""
    lines = ['tools:']
    for tool, arguments in RIGHTS[role]:
        lines += [f'  - tool: {tool}', '    arguments:']
        for name, spec in arguments.items():
            tree, uses = spec if isinstance(spec, tuple) else (spec, ())
            lines.append(f'      {name}:')
            if uses:
                lines.append('        uses:')
                lines += [f'          - {used}' for used in uses]
            lines.append('        constraint: |')
            lines.append(ind(tree, 10))
    return '\n'.join(lines) + '\n'


def role_path(role):
    return os.path.join(ROLES_DIR, f'{role}.md')


def replaced(text, role):
    """Текст файла роли с секцией `tools:` от генератора: от строки `tools:` до следующего ключа шапки или `---`."""
    lines = text.split('\n')
    start = lines.index('tools:')
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == '---' or lines[i][:1] not in ('', ' '))
    return '\n'.join(lines[:start]) + '\n' + section(role) + '\n'.join(lines[end:])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='только сравнить роли с генератором')
    parser.add_argument('--print', dest='show', choices=ROLES, help='напечатать секцию tools: роли')
    options = parser.parse_args(argv)
    if options.show:
        sys.stdout.write(section(options.show))
        return 0
    stale = []
    for role in ROLES:
        with open(role_path(role), encoding='utf-8') as stream:
            text = stream.read()
        fresh = replaced(text, role)
        if fresh == text:
            continue
        stale.append(role)
        if not options.check:
            with open(role_path(role), 'w', encoding='utf-8') as stream:
                stream.write(fresh)
    if options.check and stale:
        print(f'роли разошлись с генератором: {", ".join(stale)}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
