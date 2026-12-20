# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы трёхмерной сцены (арх §6) и их распознавание по байтам — одна таблица на модуль.

Распознавание — по байтам, не по подсказке типа (навык content-modules §1 п.2). По шапке (первые килобайты, всегда в
памяти) решается почти всё; три формата требуют больше шапки (арх §6: glTF JSON, текстовый `.m3d`, 3MF) — их
синхронный разбор отвечает «не знаю» (`UNDECIDED`), когда шапки мало, а асинхронный дочитывает: JSON — окно начала,
3MF — центральный каталог zip в хвосте. Сторона без ядра: файл импортируют процесс системы и воркер пула."""
import dataclasses
import re
import struct

#: Сколько байт начала смотрит синхронный разбор (шапка чанка — 4 КиБ, `assertions` §7а).
HEAD = 4096
#: Окно начала, которое дочитывает асинхронный разбор JSON-форматов.
JSON_WINDOW = 64 * 1024
#: Окно хвоста с центральным каталогом zip (каталог + запись конца каталога с комментарием до 64 КиБ).
ZIP_TAIL = 128 * 1024
#: Ответ «по этим байтам не решить» (отличается от «не этот формат»).
UNDECIDED = 'undecided'

M3D_MAGIC = b'M3D\0'
GLB_MAGIC = b'glTF'
PLY_MAGIC = b'ply'
CHUNK_3DS = 0x4D4D
EXR_MAGIC = b'\x76\x2f\x31\x01'
HDR_MAGICS = (b'#?RADIANCE', b'#?RGBE')
ZIP_MAGIC = b'PK\x03\x04'
MODEL_3MF = b'3D/3dmodel.model'
#: Записи OBJ, по которым шапка узнаётся как OBJ (эвристика по шапке, арх §6).
OBJ_RECORDS = (b'v', b'vt', b'vn', b'vp', b'f', b'o', b'g', b's', b'usemtl', b'mtllib', b'l', b'p')
SAT_LENGTH = re.compile(rb'@?([0-9]{1,4})[ \t]')
SAT_REAL = re.compile(rb'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


@dataclasses.dataclass(frozen=True)
class Format:
    name: str               # слово в имени эффектора: decoder_model_<name>
    hint: str               # подсказка типа
    extensions: tuple       # расширения файла, первое — основное
    title: str              # как называть агенту
    readable: bool = True
    writable: bool = True
    lossy_read: bool = True     # теряет ли чтение в `.m3d` иерархию, материалы или живые параметры
    family: str = 'model'       # слово семейства в имени эффектора (арх §9)
    lib: str = ''               # имя формата в реестре кодеков либы (`micro3d.io.common.FORMATS`)
    files: bool = False         # пишется несколькими файлами (главный + соседи: `.bin`, `.mtl`, картинки)
    exchange_only: bool = False  # явный обмен через файловые тулы, без автоматического пути к сцене и обзору


M3D = Format('x_m3d', 'model/x-m3d', ('m3d',), 'm3d', lossy_read=False, lib='m3d')
GLB = Format('gltf_binary', 'model/gltf-binary', ('glb',), 'glTF binary', lossy_read=False, lib='glb')
GLTF = Format('gltf_json', 'model/gltf+json', ('gltf',), 'glTF', lossy_read=False, lib='gltf', files=True)
OBJ = Format('obj', 'model/obj', ('obj',), 'OBJ', lossy_read=False, lib='obj', files=True)
STL = Format('stl', 'model/stl', ('stl',), 'STL', lib='stl')
PLY = Format('ply', 'model/ply', ('ply',), 'PLY', lib='ply')
THREEMF = Format('3mf', 'model/3mf', ('3mf',), '3MF', lib='3mf')
THREEDS = Format('x_3ds', 'application/x-3ds', ('3ds',), '3DS', writable=False, lib='3ds')
DXF = Format('vnd_dxf', 'image/vnd.dxf', ('dxf',), 'DXF', lib='dxf')
SAT = Format('x_sat', 'model/x-sat', ('sat',), 'ACIS SAT', lib='sat', exchange_only=True)
#: Картинки с плавающей точкой — кодеки этого модуля до переезда в модуль картинок (арх §6, решение владельца 03.11).
EXR = Format('x_exr', 'image/x-exr', ('exr',), 'OpenEXR', lossy_read=False, family='image')
HDR = Format('vnd_radiance', 'image/vnd.radiance', ('hdr',), 'Radiance HDR', lossy_read=False, family='image')

MODELS = (M3D, GLB, GLTF, OBJ, STL, PLY, THREEMF, THREEDS, DXF, SAT)
PICTURES = (EXR, HDR)
ALL = MODELS + PICTURES
#: Подсказки соседних файлов многофайловых форматов (glTF JSON — `.bin` и картинки, OBJ — `.mtl` и картинки).
NEIGHBOUR_HINTS = {'.bin': 'application/octet-stream', '.mtl': 'model/mtl', '.png': 'image/png',
                   '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
BY_NAME = {fmt.name: fmt for fmt in ALL}
BY_HINT = {fmt.hint: fmt for fmt in ALL}
#: Просмотр по запросу пользователя включает форматы обмена, для которых нет автоматического обзора.
VIEWER_HINTS = tuple(fmt.hint for fmt in MODELS if fmt.readable)
MODEL_HINTS = tuple(fmt.hint for fmt in MODELS if not fmt.exchange_only)
#: Форматы, которым шапки бывает мало (арх §6: «асинхронно»).
NEEDS_MORE = (GLTF, THREEMF)


def _json_kind(data):
    """Чей это JSON по началу: `.m3d` текстом (`{"m3d": …}`), glTF (`"asset"` с `"version"`), иной; `UNDECIDED` —
    окна мало, чтобы решить."""
    text = data.lstrip(b' \t\r\n\xef\xbb\xbf')
    if not text.startswith(b'{'):
        return None
    if b'"m3d"' in text[:256]:
        return M3D
    if b'"asset"' in text and b'"version"' in text:
        return GLTF
    return UNDECIDED


def _stl_binary(head, size):
    """Двоичный STL: 80 байт заголовка, счётчик треугольников, сходящийся с длиной (арх §6)."""
    if size < 84 or len(head) < 84:
        return False
    (count,) = struct.unpack_from('<I', head, 80)
    return size == 84 + 50 * count


def _stl_text(head):
    text = head.lstrip().lower()
    return text.startswith(b'solid') and b'facet' in text


def _obj(head):
    """OBJ — строки записей `v`/`f`/`o`/`g` в шапке, без двоичного мусора (эвристика по шапке, арх §6)."""
    if b'\0' in head:
        return False
    seen = 0
    for line in head.splitlines()[:200]:
        word = line.strip().split(b' ', 1)[0]
        if not word or word.startswith(b'#'):
            continue
        if word not in OBJ_RECORDS:
            return False
        seen += word in (b'v', b'f')
    return seen > 0


def _3ds(head, size):
    """3DS: главный чанк `0x4D4D` с длиной, не больше файла."""
    if len(head) < 6:
        return False
    chunk_id, length = struct.unpack_from('<HI', head, 0)
    return chunk_id == CHUNK_3DS and 6 < length <= size


def _dxf(head):
    """Text DXF starts with SECTION after optional 999 comments. Keep code/value pairs aligned."""
    lines = head.removeprefix(b'\xef\xbb\xbf').splitlines()
    for i in range(0, len(lines) - 1, 2):
        code = lines[i].strip()
        if code != b'999':
            return code == b'0' and lines[i + 1].strip().upper() == b'SECTION'
    return False


def _sat(head):
    """ACIS SAT header, with byte counts used by both Autodesk and Spatial writers."""
    lines = head.split(b'\n', 3)
    if len(lines) != 4:
        return False
    header = lines[0].split()
    if len(header) != 4 or not all(word.isdigit() for word in header):
        return False
    metadata = lines[1].lstrip(b' \t')
    for _ in range(3):
        prefix = SAT_LENGTH.match(metadata)
        if prefix is None:
            return False
        end = prefix.end() + int(prefix[1])
        if end > len(metadata) or metadata[end:end + 1] not in (b'', b' ', b'\t', b'\r'):
            return False
        metadata = metadata[end:].lstrip(b' \t')
    units = lines[2].split()
    return not metadata.strip() and len(units) == 3 and all(SAT_REAL.fullmatch(word) for word in units)


def recognize_head(head, size):
    """Формат по шапке → `Format`, `None` (не сцена и не картинка модуля) или `UNDECIDED` (решит только чтение дальше
    шапки: JSON-форматы, zip, который может быть 3MF)."""
    if head.startswith(M3D_MAGIC):
        return M3D
    if head.startswith(GLB_MAGIC):
        return GLB
    if head.startswith(EXR_MAGIC):
        return EXR
    if head.startswith(HDR_MAGICS):
        return HDR
    if head[:4] == PLY_MAGIC + b'\n' or head[:5] == PLY_MAGIC + b'\r\n':
        return PLY
    if head.startswith(ZIP_MAGIC):
        return THREEMF if MODEL_3MF in head else UNDECIDED
    json = _json_kind(head)
    if json is not None:
        if json is UNDECIDED and size <= len(head):
            return None             # весь файл в шапке, а решить нечем: не наш JSON
        return json
    if _stl_binary(head, size) or _stl_text(head):
        return STL
    if _3ds(head, size):
        return THREEDS
    if _dxf(head):
        return DXF
    if _sat(head):
        return SAT
    if _obj(head):
        return OBJ
    return None


def recognize_more(start, tail, size):
    """Доразбор после `UNDECIDED`: `start` — окно начала (JSON), `tail` — окно хвоста (каталог zip)."""
    if start.startswith(ZIP_MAGIC):
        return THREEMF if MODEL_3MF in tail else None
    json = _json_kind(start)
    return None if json is UNDECIDED else json
