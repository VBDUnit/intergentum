# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка описаний макроблоков из плоских массивов, которые вернуло нативное ядро.

Ядро отдаёт три массива целых чисел: описания фиксированного шага, партиции движения
и коэффициенты. Здесь они превращаются в привычные объекты, которые ждёт сборка кадра.

Референс при этом НЕ ТРОГАЕТСЯ: чистый Python-путь строит те же объекты
сам, а этот модуль лишь повторяет их структуру с другой стороны.

Раскладка задана в h264dec_rust/src/output.rs и должна меняться только вместе с ней.
"""

# --- раскладка описания макроблока (должна совпадать с output.rs) ---
DESC_STRIDE = 40
D_KIND = 0          # 0 = внутрикадровый, 1 = межкадровый, 2 = пропущенный
D_MX = 1
D_MY = 2
D_MB_TYPE = 3
D_QP = 4
D_IS_I16 = 5
D_I16MODE = 6
D_CHROMA_MODE = 7
D_USE_TR8 = 8
D_CBP_LUMA = 9
D_CBP_CHROMA = 10
D_NPARTS = 11
D_COEFF_OFF = 12
D_COEFF_LEN = 13
D_IS_PCM = 14
D_I4_BASE = 15      # 16 режимов предсказания 4x4
D_I8_BASE = 31      # 4 режима предсказания 8x8

PART_STRIDE = 8
P_PX, P_PY, P_PW, P_PH, P_REFIDX, P_MVX, P_MVY, P_LIST = range(8)

# условные номера блоков коэффициентов (их присваивает ядро)
BLK_LUMA_DC = 100          # постоянная составляющая яркости
BLK_CHROMA_DC = 200        # 200 + номер компоненты
BLK_CHROMA_AC = 210        # 210 + (компонента * 4 + блок)

KIND_INTRA, KIND_INTER, KIND_SKIP = 0, 1, 2


def _split_coeff_blocks(coeff, off, length):
    """Разобрать участок массива коэффициентов на блоки.

    Формат, который пишет ядро: [номер блока][сколько значений][значения...].
    Номер нужен, чтобы не гадать, к какому подблоку относятся значения —
    коэффициенты разрежены, и подряд идут только непустые.
    """
    out = {}
    i = off
    end = off + length
    while i + 1 < end:
        blk = coeff[i]
        n = coeff[i + 1]
        out[blk] = list(coeff[i + 2:i + 2 + n])
        i += 2 + n
    return out


def build_mb_list(desc, parts, coeff, n_mb, zigzag4, blk4_inv, mbdata_cls,
                  ref_uid=None, tag="ic"):
    """Собрать список (вид, описание) для фазы сборки кадра.

    zigzag4 / blk4_inv передаются снаружи, чтобы модуль не тянул зависимости:
    порядок обхода коэффициентов и нумерация блоков 4x4 — свойства декодера.

    tag — метка для сборки кадра. Она зависит от ТИПА СЛАЙСА, а не от типа
    макроблока: в P-слайсе внутрикадровый макроблок всё равно помечается "pc",
    а разбирается по своему полю is_intra. Референс делает так же.

    ref_uid(refidx, list1) -> номер опорной картинки в буфере. Ядро его НЕ ЗНАЕТ и
    знать не должно: буфером кадров управляет Python (ядру нельзя
    трогать ничего внешнего). Поэтому номер подставляется здесь.
    """
    result = []
    part_pos = 0
    for i in range(n_mb):
        b = i * DESC_STRIDE
        kind = desc[b + D_KIND]
        m = mbdata_cls()
        m.mx = desc[b + D_MX]
        m.my = desc[b + D_MY]
        m.is_intra = (kind == KIND_INTRA)
        # У ПРОПУЩЕННОГО макроблока поля качества нет вовсе — референс его не
        # выставляет, и сборка кадра на это рассчитывает. Ставим только там,
        # где оно действительно есть.
        if kind != KIND_SKIP:
            m.qp = desc[b + D_QP]

        nparts = desc[b + D_NPARTS]
        if nparts:
            pl = []
            for k in range(nparts):
                p = part_pos + k * PART_STRIDE
                ri = parts[p + P_REFIDX]
                lst = parts[p + P_LIST]
                # Индекс -1 значит «этот список не используется» — номера картинки
                # у такой партиции нет, и запрашивать его нельзя (референс бросит
                # ошибку «индекс вне списка»).
                uid = ref_uid(ri, bool(lst)) if (ref_uid and ri >= 0) else 0
                # формат совпадает с тем, что строит референс:
                # (смещение x, смещение y, ширина, высота, индекс опоры,
                #  НОМЕР опорной картинки, вектор x, вектор y)
                pl.append((parts[p + P_PX], parts[p + P_PY],
                           parts[p + P_PW], parts[p + P_PH],
                           ri, uid, parts[p + P_MVX], parts[p + P_MVY]))
            part_pos += nparts * PART_STRIDE
            m.parts = pl
        else:
            # Референс ставит None, а не пустой список: сборка проверяет
            # именно «нет партиций», и пустой список эту проверку не проходит.
            m.parts = None

        blocks = _split_coeff_blocks(coeff, desc[b + D_COEFF_OFF],
                                     desc[b + D_COEFF_LEN])

        if kind == KIND_SKIP:
            m.res_luma = None
            if tag == "bc":
                # Пропущенный макроблок в B — это ПРЯМОЕ предсказание: вектор
                # выводится из соседей, и сборка ждёт задачи, а не партиции.
                bp = []
                raw = m.parts or []
                for k in range(0, len(raw), 2):
                    p0 = raw[k]
                    p1 = raw[k + 1] if k + 1 < len(raw) else None
                    r0 = p0[4]
                    r1 = p1[4] if p1 else -1
                    pred = ("Bi" if (r0 >= 0 and r1 >= 0)
                            else ("L0" if r0 >= 0 else "L1"))
                    bp.append((p0[0], p0[1], p0[2], p0[3], pred,
                               p0[6], p0[7], max(r0, 0),
                               (p1[6] if p1 else 0), (p1[7] if p1 else 0),
                               max(r1, 0)))
                m.is_bdirect = True
                m.mc_tasks = bp
                m.parts = None
            else:
                m.is_pskip = True
            result.append((tag, m))
            continue

        if kind == KIND_INTER:
            m.res_luma = _build_res(blocks, desc, b, zigzag4) if blocks else None
            if tag == "bc":
                # B-макроблок: сборка ждёт b_parts — по ОДНОЙ записи на партицию,
                # с направлением и ОБОИМИ векторами сразу. Ядро отдаёт по две
                # записи (список 0 и список 1) — склеиваем их попарно.
                bp = []
                raw = m.parts or []
                for k in range(0, len(raw), 2):
                    p0 = raw[k]
                    p1 = raw[k + 1] if k + 1 < len(raw) else None
                    px, py, pw, ph = p0[0], p0[1], p0[2], p0[3]
                    r0 = p0[4]
                    r1 = p1[4] if p1 else -1
                    if r0 >= 0 and r1 >= 0:
                        pred = "Bi"
                    elif r0 >= 0:
                        pred = "L0"
                    else:
                        pred = "L1"
                    bp.append((px, py, pw, ph, pred,
                               p0[6], p0[7], max(r0, 0),
                               (p1[6] if p1 else 0), (p1[7] if p1 else 0), max(r1, 0)))
                # Три РАЗНЫХ формата в зависимости от типа B-макроблока:
                #   обычный (16x16/16x8/8x16) -> b_parts
                #   прямое предсказание (тип 0) и разбиение 8x8 (тип 22) -> mc_tasks
                # Сборка выбирает по флагам is_bdirect / is_b8x8.
                mbt = desc[b + D_MB_TYPE]
                if mbt == 0:
                    m.is_bdirect = True
                    m.mc_tasks = bp
                    m.b_parts = None
                elif mbt == 22:
                    m.is_b8x8 = True
                    m.mc_tasks = bp
                    m.b_parts = None
                else:
                    m.b_parts = bp
                m.parts = None
            result.append((tag, m))
            continue

        # внутрикадровый
        # Тип макроблока ядро отдаёт, но сборка его не переносила. Реконструкции
        # он не нужен, поэтому пропуск был незаметен; единая точка записи полей
        # (commit_mb) обнаружила его на первом же макроблоке.
        m.mb_type = desc[b + D_MB_TYPE]
        m.is_i16 = bool(desc[b + D_IS_I16])
        m.i16mode = desc[b + D_I16MODE]
        m.chroma_mode = desc[b + D_CHROMA_MODE]
        m.use_tr8 = bool(desc[b + D_USE_TR8])
        m.cbp_luma = desc[b + D_CBP_LUMA]
        m.cbp_chroma = desc[b + D_CBP_CHROMA]
        m.is_pcm_done = bool(desc[b + D_IS_PCM])
        i4 = [desc[b + D_I4_BASE + k] for k in range(16)]
        m.i4 = None if i4[0] < 0 else i4
        i8 = [desc[b + D_I8_BASE + k] for k in range(4)]
        m.i8modes = None if i8[0] < 0 else i8

        # коэффициенты яркости: раскладываем из порядка обхода в растровый
        coeff_luma = {}
        for blk, vals in blocks.items():
            if blk == BLK_LUMA_DC:
                dc = [0] * 16
                for s, v in enumerate(vals):
                    dc[zigzag4[s]] = v
                m.coeff_luma_dc = dc
            elif 0 <= blk < 16:
                raster = [0] * 16
                if m.is_i16:
                    # при предсказании 16x16 постоянная составляющая идёт отдельно,
                    # поэтому значения смещены на одну позицию
                    for s, v in enumerate(vals):
                        raster[zigzag4[s + 1]] = v
                else:
                    for s, v in enumerate(vals):
                        raster[zigzag4[s]] = v
                coeff_luma[blk] = raster
        # При предсказании 16x16 референс создаёт ПУСТЫШКИ для всех 16 блоков и
        # для постоянной составляющей, даже когда коэффициентов нет вовсе.
        # Сборка кадра на них рассчитывает, поэтому повторяем это поведение.
        if m.is_i16:
            for blk in range(16):
                if blk not in coeff_luma:
                    coeff_luma[blk] = [0] * 16
            if not hasattr(m, "coeff_luma_dc") or m.coeff_luma_dc is None:
                m.coeff_luma_dc = [0] * 16
        m.coeff_luma = coeff_luma
        if not hasattr(m, "coeff_luma_dc"):
            m.coeff_luma_dc = None

        # цветность
        cdc = [None, None]
        cac = [{}, {}]
        for blk, vals in blocks.items():
            if BLK_CHROMA_DC <= blk < BLK_CHROMA_DC + 2:
                cdc[blk - BLK_CHROMA_DC] = list(vals)
            elif BLK_CHROMA_AC <= blk < BLK_CHROMA_AC + 8:
                idx = blk - BLK_CHROMA_AC
                comp, cb = idx // 4, idx % 4
                raster = [0] * 16
                for s, v in enumerate(vals):
                    raster[zigzag4[s + 1]] = v
                cac[comp][cb] = raster
        m.coeff_chroma_dc = cdc
        m.coeff_chroma_ac = cac
        result.append((tag, m))
    return result


def _build_res(blocks, desc, b, zigzag4):
    """Невязка межкадрового макроблока в формате, который ждёт сборка."""
    luma4 = {}
    for blk, vals in blocks.items():
        if 0 <= blk < 16:
            raster = [0] * 16
            for s, v in enumerate(vals):
                raster[zigzag4[s]] = v
            luma4[blk] = raster
    cdc = [None, None]
    cac = [{}, {}]
    for blk, vals in blocks.items():
        if BLK_CHROMA_DC <= blk < BLK_CHROMA_DC + 2:
            cdc[blk - BLK_CHROMA_DC] = list(vals)
        elif BLK_CHROMA_AC <= blk < BLK_CHROMA_AC + 8:
            idx = blk - BLK_CHROMA_AC
            comp, cb = idx // 4, idx % 4
            raster = [0] * 16
            for s, v in enumerate(vals):
                raster[zigzag4[s + 1]] = v
            cac[comp][cb] = raster
    return {
        "tr8": bool(desc[b + D_USE_TR8]),
        "cbp_luma": desc[b + D_CBP_LUMA],
        "cbp_chroma": desc[b + D_CBP_CHROMA],
        "qp": desc[b + D_QP],
        "luma8": None,
        "luma4": luma4,
        "cdc": cdc,
        "cac": cac,
    }
