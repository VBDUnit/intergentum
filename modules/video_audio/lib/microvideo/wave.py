# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Волна по строкам макроблоков: сборка и фильтрация кадра в процессах.

Разборщик (родитель) пишет описание макроблоков в общую память по ходу разбора
и двигает счётчик прогресса строки. Воркеры едут волной следом: макроблок (x, y)
собирается, когда разбор дошёл до него и строка y-1 собрана до x+2. Разбор и
сборка идут одновременно; описания макроблоков не сериализуются — воркер читает
их из общей памяти. Фильтрация — вторая фаза теми же процессами: строку y можно
фильтровать, когда строка y-1 ушла вперёд на два макроблока (фильтр пишет и в
соседа слева, отступ 1 даёт расхождения).

Процессы, общая память, условия и каналы — только через дверь хоста.
"""
from array import array as _array

from .host import get_host
from . import layout as _L
_L.require(__name__, "99872e266920")  # штамп раскладки: см. layout.py
from . import h264dec as H
from . import framemb as _FMB
from . import coeffslot as _CS


def _array_i(seq):
    return _array("i", seq)


class WaveWorkerError(H.H264Error):
    """Воркер волны получил задачу без доли бюджета."""


class _FakePic:
    """Подделка Picture для _mc_part/_apply_inter_residual: только буферы+размеры."""
    __slots__ = ("Y", "Cb", "Cr", "w", "h", "cw", "ch", "poc")


class _FakeRef:
    """Подделка ref-объекта (.pic + .uid)."""
    __slots__ = ("pic", "uid", "lt")



class _ReconSD:
    """Минимальный sd для inter+intra recon. Строится в воркере из _ReconCtx + shm-кадр.
    Intra/gather/доступность методы ЗАИМСТВОВАНЫ у SliceDec (чистые от pic + grid-полей)."""
    _gather4 = H.SliceDec._gather4
    _gather8 = H.SliceDec._gather8
    _intra4 = H.SliceDec._intra4
    _intra8 = H.SliceDec._intra8
    _intra16 = H.SliceDec._intra16
    _intra_chroma = H.SliceDec._intra_chroma
    iavail = H.SliceDec.iavail
    avail = H.SliceDec.avail
    mb_addr = H.SliceDec.mb_addr
    _filter_intra8_refs = staticmethod(H.SliceDec._filter_intra8_refs)
    core = None                          # воркер собирает на Python
    stats = None

    def __init__(self, ctx, pic, list0, list1):
        self.pic = pic
        self.list0 = list0
        self.list1 = list1
        self.wp = ctx.wp
        self.ls4 = ctx.ls4
        self.ls8 = ctx.ls8
        self._chroma_qp_offset = ctx.pps_chroma_qp_offset
        self._second = ctx.pps_second_chroma_qp_offset
        # доля бюджета кадра, выданная этому воркеру (кортизол уже поделён на N
        # родителем — воркеры волны живут ОДНОВРЕМЕННО, их память складывается).
        share = getattr(ctx, "limits_share", None)
        if share is None:
            # без выданной доли работать нельзя: это означало бы незащищённый путь
            raise WaveWorkerError("wave worker got no budget share")
        self.limits = H.Limits(**share)
        self.h = H.Homeostasis(self.limits, multiplier=1.0)
        self.h.touch("wave-worker")          # воркер сам платит за вход
        self.mb_tax = self.limits.mb_tax     # кэш: горячий цикл по MB (как в SliceDec)
        # grid-метаданные для intra-предсказания
        self.mbW = ctx.mbW; self.mbH = ctx.mbH
        self.cur_slice = ctx.cur_slice
        self.constrained_intra = ctx.constrained_intra
        self.mb_avail = ctx.mb_avail
        self.mb_intra = ctx.mb_intra
        self.mb_slice = ctx.mb_slice
        # pps-подделка (нужен .chroma_qp_offset / .second_chroma_qp_offset)
        self.pps = type("P", (), {"chroma_qp_offset": ctx.pps_chroma_qp_offset,
                                  "second_chroma_qp_offset": ctx.pps_second_chroma_qp_offset,
                                  "weighted_bipred_idc": ctx.weighted_bipred_idc})()
        self.pic.poc = ctx.pic_poc

    def ls4_for(self, is_intra, comp):
        if self.ls4 is None:
            return None
        return self.ls4[(0 if is_intra else 3) + comp]

    def ls8_for(self, is_intra):
        if self.ls8 is None:
            return None
        return self.ls8[(0 if is_intra else 1)]



class _DbkSD:
    """Минимальный контекст для _deblock_mb в воркере: только то, что он читает."""
    __slots__ = ("pic", "pps", "mbW", "mbH", "W4",
                 "mb_avail", "mb_ddf", "mb_ao", "mb_bo", "mb_slice", "mb_qp", "mb_tr8",
                 "nz4", "intra4", "mvx4", "mvy4", "refid4",
                 # B-слайсы: сила фильтра считается по ОБОИМ спискам опор (8.7.2.1).
                 # Без этих полей _bs_edge молча уходит в ветку P (там getattr с
                 # умолчанием) и даёт систематически другой результат на B-кадрах.
                 "_is_b_slice", "mvx4_l1", "mvy4_l1", "refid4_l1", "h", "limits")

    def __init__(self, meta, pic, arrays):
        self.pic = pic
        self.pps = meta["pps"]
        self.mbW = meta["mbW"]; self.mbH = meta["mbH"]; self.W4 = meta["W4"]
        (self.mb_avail, self.mb_ddf, self.mb_ao, self.mb_bo, self.mb_slice,
         self.mb_qp, self.mb_tr8, self.nz4, self.intra4,
         self.mvx4, self.mvy4, self.refid4,
         self.mvx4_l1, self.mvy4_l1, self.refid4_l1) = arrays
        self._is_b_slice = meta["is_b"]


class _Pic:
    __slots__ = ("Y", "Cb", "Cr", "w", "h", "cw", "ch")



SPIN_LIMIT = 20000
LEAD = 2                    # отступ строк фильтрации, в макроблоках
MAX_REF_SLOTS = 16
_ROW_DONE = 1 << 30          # маркер в progress_parse[y]: строка полностью выложена

# Как часто родитель будит воркеров во время выкладки макроблоков.
#
# Раньше будил на КАЖДОМ — 8160 межпроцессных уведомлений на кадре 1080p, и все
# шестнадцать воркеров сходились на одном условии. Это была не синхронизация,
# а очередь за локом.
#
# Воркер и так крутит спин по счётчику прогресса, поэтому редкое пробуждение
# ничего не ломает: он увидит продвижение сам. Уведомление нужно лишь тем, кто
# успел припарковаться. Конец строки помечается отдельно и будит сразу.
_NOTIFY_EVERY = 64

_KC = {"i": 0, "ic": 1, "pc": 2, "bc": 3, "p": 4, "b": 5}
_CK = {v: k for k, v in _KC.items()}



def _run_deblock_phase(meta, planes, arrs, next_row, progress, cond, spin_limit):
    """ФАЗА ФИЛЬТРАЦИИ границ — та же волна по строкам, но свои зависимости.

    Строку y можно фильтровать, когда строка y-1 ушла вперёд НА ДВА макроблока: фильтр
    не только читает соседа, но и ПИШЕТ в него (3 пикселя слева от границы), поэтому
    правый-нижний угол левого макроблока перезаписывается, пока его может читать
    горизонтальный край макроблока снизу. Отступ 1 даёт расхождения (проверено).

    Кадр УЖЕ лежит в общей памяти после сборки — фильтруем его на месте.
    """
    mbW = meta["mbW"]; mbH = meta["mbH"]
    ysz, csz = meta["ysz"], meta["csz"]
    n, n4 = meta["n"], meta["n4"]

    pic = _Pic()
    pic.Y = planes[0].buf[:ysz]
    pic.Cb = planes[1].buf[:csz]
    pic.Cr = planes[2].buf[:csz]
    pic.w = meta["w"]; pic.h = meta["h"]
    pic.cw = meta["cw"]; pic.ch = meta["ch"]

    b = [a.buf for a in arrs]
    iv_slice = b[4].cast('i'); iv_ao = b[2].cast('i'); iv_bo = b[3].cast('i')
    iv_mvx = b[9].cast('i'); iv_mvy = b[10].cast('i'); iv_ref = b[11].cast('i')
    iv_mvx1 = b[12].cast('i'); iv_mvy1 = b[13].cast('i'); iv_ref1 = b[14].cast('i')
    arrays = (b[0][:n], b[1][:n], iv_ao, iv_bo, iv_slice, b[5][:n], b[6][:n],
              b[7][:n4], b[8][:n4], iv_mvx, iv_mvy, iv_ref, iv_mvx1, iv_mvy1, iv_ref1)
    sd = _DbkSD(meta, pic, arrays)
    try:
        while True:
            with next_row.get_lock():
                y = next_row[0]
                if y >= mbH:
                    break
                next_row[0] = y + 1
            for x in range(mbW):
                if y > 0:
                    need = min(x + LEAD, mbW)
                    rounds = 0
                    while progress[y - 1] < need:
                        rounds += 1
                        if rounds >= spin_limit:
                            break
                    if progress[y - 1] < need:
                        with cond:
                            while progress[y - 1] < need:
                                cond.wait(timeout=1.0)
                H._deblock_mb(sd, x, y)
                progress[y] = x + 1
                # Будить ждущих раз в 64 макроблока, а не после каждого: 8160
                # межпроцессных уведомлений на кадр при 16 воркерах — толкотня на
                # одном замке. Ждущие сначала крутятся по прогрессу, потом ждут с
                # таймаутом, как в сборке.
                if (x & 63) == 63:
                    with cond:
                        cond.notify_all()
            progress[y] = mbW
            with cond:
                cond.notify_all()
    finally:
        for v in (iv_slice, iv_ao, iv_bo, iv_mvx, iv_mvy, iv_ref,
                  iv_mvx1, iv_mvy1, iv_ref1):
            v.release()
        pic.Y = pic.Cb = pic.Cr = None
        for f in ("mb_avail", "mb_ddf", "mb_qp", "mb_tr8", "nz4", "intra4",
                  "mb_ao", "mb_bo", "mb_slice", "mvx4", "mvy4", "refid4",
                  "mvx4_l1", "mvy4_l1", "refid4_l1"):
            setattr(sd, f, None)




class _MBXY:
    """Всё, что сборке макроблока нужно от описания: координаты."""
    __slots__ = ("mx", "my")




def _recon_dispatch(sd, kind, mbd):
    if kind == "i":
        H._recon_mb_i(sd, mbd)
    elif kind == "ic":
        H._recon_mb_i_cabac(sd, mbd)
    elif kind == "pc":
        H._recon_mb_p_cabac(sd, mbd)
    elif kind == "bc":
        H._recon_mb_b_cabac(sd, mbd)
    elif kind == "b":
        H._recon_mb_b(sd, mbd)
    else:
        H._recon_mb_p(sd, mbd)


def _worker(parent_layout, wid, shm_names, ref_shm_names, coeff_names,
            grid_names, dbk_names,
            prog_info, pipe_recv,
            next_row, mb_offset,
            cond, generation, gen_cond, done_count, done_cond, ctrl, spin_limit):
    # Раскладка родителя против своей — до любой работы с общей памятью.
    # Разные версии файлов у процессов дают внятную ошибку здесь, а не
    # порчу данных или «memoryview assignment» через сотни строк.
    _L.check_worker(parent_layout)
    host = get_host()
    # Слот коэффициентов: разборщик уже написал сюда числа, читаем на месте.
    coeff_shm = host.shm_attach(coeff_names[0])
    coeff_dc_shm = host.shm_attach(coeff_names[1])
    coeff_mv = memoryview(coeff_shm.buf).cast('h')
    coeff_dc_mv = memoryview(coeff_dc_shm.buf).cast('h')
    fm_shm = host.shm_attach(coeff_names[2])
    fm_max_mb = coeff_names[3]
    # Счётчики прогресса — общая память без локов. Открываем сегмент
    # и раскладываем на три участка: фильтрация, разбор, реконструкция.
    prog_name, max_mbh = prog_info
    prog_shm = host.shm_attach(prog_name)
    _pv = memoryview(prog_shm.buf).cast('i')
    dbk_progress = _pv[0:max_mbh]
    progress_parse = _pv[max_mbh:2 * max_mbh]
    progress_recon = _pv[2 * max_mbh:3 * max_mbh]
    shms = [host.shm_attach(n) for n in shm_names]
    ref_slots = [host.shm_attach(n) for n in ref_shm_names]
    grid_avail = host.shm_attach(grid_names[0])
    grid_intra = host.shm_attach(grid_names[1])
    grid_slice = host.shm_attach(grid_names[2])
    # Блоки таблиц для ФАЗЫ ФИЛЬТРАЦИИ: те же процессы обслуживают обе фазы (они идут
    # по очереди — сначала собирается весь кадр, потом фильтруется), поэтому держать
    # второй пул процессов незачем. Роль приходит в задаче.
    dbk_arrs = [host.shm_attach(n) for n in dbk_names]
    last_gen = 0
    try:
        while True:
            with gen_cond:
                while generation[0] == last_gen and ctrl[0] >= 0:
                    gen_cond.wait(timeout=5.0)
                if ctrl[0] < 0:
                    break
                last_gen = generation[0]
            try:
                msg = pipe_recv.recv()
            except (EOFError, OSError):
                break
            if msg is None:
                break
            if msg[0] == "deblock":                 # ФАЗА ФИЛЬТРАЦИИ
                _run_deblock_phase(msg[1], shms, dbk_arrs, next_row, dbk_progress,
                                   cond, spin_limit)
                with done_cond:
                    done_count[0] += 1
                    done_cond.notify_all()
                continue
            ctx, sizes, mbw, mbh = msg[1]
            pic = _FakePic()
            pic.Y = shms[0].buf[:sizes[0]]
            pic.Cb = shms[1].buf[:sizes[1]]
            pic.Cr = shms[2].buf[:sizes[2]]
            pic.w = ctx.w; pic.h = ctx.h; pic.cw = ctx.cw; pic.ch = ctx.ch
            list0 = _refs_from_shm(ctx.list0_uids, ref_slots, ctx.ref_slot_map, ctx.ref_meta)
            list1 = _refs_from_shm(ctx.list1_uids, ref_slots, ctx.ref_slot_map, ctx.ref_meta)
            sd = _ReconSD(ctx, pic, list0, list1)
            xy = _MBXY()                     # координаты текущего макроблока воркера
            # воркер вооружён сам — пачкой на строку (работу родитель уже
            # оплатил авансом при разборе; это страховка слоя, не бухгалтерия).
            row_rate = sd.mb_tax + H._MC_WORST * sd.limits.px_tax
            # Слот коэффициентов — тот же, что писал разборщик. Никаких копий:
            # рабочий процесс читает ровно те числа, что уже лежат в памяти.
            sd.coeff = coeff_mv
            sd.coeff_luma_dc = coeff_dc_mv
            nmb = mbw * mbh
            # Поля макроблока — вид поверх того же сегмента, что заполнил родитель.
            sd.fm = _FMB.FrameMB.over_shm(fm_shm.buf, nmb, fm_max_mb)
            sd.mb_avail = grid_avail.buf[:nmb]
            sd.mb_intra = grid_intra.buf[:nmb]
            sd.mb_slice = grid_slice.buf.cast('i')
            try:
                while True:
                    with next_row.get_lock():
                        y = next_row[0]
                        if y >= mbh:
                            break
                        next_row[0] = y + 1
                    sd.h.tax(mbw, row_rate, "wave-row")     # пачка: строка целиком
                    for x in range(mbw):
                        addr = y * mbw + x
                        # усл.1: парсер выложил блок (или строка кончилась)
                        rounds = 0
                        while progress_parse[y] <= x and progress_parse[y] != _ROW_DONE:
                            rounds += 1
                            if rounds >= spin_limit:
                                break
                        if progress_parse[y] <= x and progress_parse[y] != _ROW_DONE:
                            with cond:
                                while progress_parse[y] <= x and progress_parse[y] != _ROW_DONE:
                                    cond.wait(timeout=1.0)
                        if progress_parse[y] == _ROW_DONE and mb_offset[addr] < 0:
                            break                       # строка выложена, но этого MB нет
                        # усл.2: верхний сосед реконструирован
                        if y > 0:
                            need = min(x + 2, mbw)
                            rounds = 0
                            while progress_recon[y - 1] < need:
                                rounds += 1
                                if rounds >= spin_limit:
                                    break
                            if progress_recon[y - 1] < need:
                                with cond:
                                    while progress_recon[y - 1] < need:
                                        cond.wait(timeout=1.0)
                        kind_code = mb_offset[addr]
                        if kind_code < 0:
                            progress_recon[y] = x + 1
                            continue
                        # Описание не распаковывается — его нет. Сборке нужны
                        # только координаты; всё остальное она читает из fm.
                        xy.mx = x; xy.my = y
                        _recon_dispatch(sd, _CK[kind_code], xy)
                        progress_recon[y] = x + 1
                        with cond:
                            cond.notify_all()
                    progress_recon[y] = mbw
                    with cond:
                        cond.notify_all()
            finally:
                sd.mb_slice.release()
                sd.mb_avail = sd.mb_intra = None
                sd.fm.release()          # виды полей — до закрытия сегмента
            pic.Y = pic.Cb = pic.Cr = None
            for r in (list0 + list1):
                if r is not None:
                    r.pic.Y = r.pic.Cb = r.pic.Cr = None
            with done_cond:
                done_count[0] += 1
                done_cond.notify_all()
    finally:
        # Представления памяти УДЕРЖИВАЮТ сегмент: пока жив хоть один
        # memoryview, отключиться от сегмента нельзя. Сначала отпускаем
        # представления, затем отключаемся.
        for _v in (dbk_progress, progress_parse, progress_recon, _pv, coeff_mv, coeff_dc_mv):
            _v.release()
        for blk in ([prog_shm, coeff_shm, coeff_dc_shm, fm_shm] + shms + ref_slots
                    + dbk_arrs + [grid_avail, grid_intra, grid_slice]):
            blk.close()


# _refs_from_shm — как в d5_wavepool (референсы из shm-слотов)
def _refs_from_shm(uids, ref_slots, ref_slot_map, ref_meta):
    out = []
    for uid in uids:
        if uid is None or uid not in ref_slot_map:
            out.append(None); continue
        slot = ref_slot_map[uid]
        w, h, cw, ch, poc, lt = ref_meta[uid]
        ysz = w * h; csz = cw * ch
        buf = ref_slots[slot]
        fp = _FakePic()
        fp.Y = buf.buf[:ysz]
        fp.Cb = buf.buf[ysz:ysz + csz]
        fp.Cr = buf.buf[ysz + csz:ysz + 2 * csz]
        fp.w = w; fp.h = h; fp.cw = cw; fp.ch = ch; fp.poc = poc
        fr = _FakeRef(); fr.pic = fp; fr.uid = uid; fr.lt = lt
        out.append(fr)
    return out


class _ReconCtxShm:
    """Крошечный контекст: метаданные + карта референсов + ДОЛЯ БЮДЖЕТА воркера
    Пикселей и описаний макроблоков тут нет — они в общей памяти."""
    def __init__(self, sd, ref_slot_map, ref_meta, limits_share=None):
        self.limits_share = limits_share      # доля бюджета кадра этому воркеру
        self.pps_chroma_qp_offset = sd.pps.chroma_qp_offset
        self.pps_second_chroma_qp_offset = sd.pps.second_chroma_qp_offset
        self.wp = sd.wp
        self.ls4 = sd.ls4
        self.ls8 = sd.ls8
        self.w = sd.pic.w; self.h = sd.pic.h
        self.cw = sd.pic.cw; self.ch = sd.pic.ch
        self.weighted_bipred_idc = getattr(sd.pps, "weighted_bipred_idc", 0)
        self.pic_poc = sd.pic.poc
        self.mbW = sd.mbW; self.mbH = sd.mbH
        self.cur_slice = sd.cur_slice
        self.constrained_intra = sd.constrained_intra
        self.mb_avail = bytes(sd.mb_avail)
        self.mb_intra = bytes(sd.mb_intra)
        self.mb_slice = list(sd.mb_slice)
        self.list0_uids = [r.uid if (r is not None and getattr(r, "pic", None)) else None
                           for r in sd.list0]
        self.list1_uids = [r.uid if (r is not None and getattr(r, "pic", None)) else None
                           for r in sd.list1]
        self.ref_slot_map = ref_slot_map
        self.ref_meta = ref_meta


class DirigentPool:
    """Персистентный пул + дирижёр. Родитель парсит и выкладывает MB в shm по ходу
    (emit), воркеры реконструируют волной следом. Один пул на декод."""

    def __init__(self, max_w, max_h, workers=4, spin_limit=SPIN_LIMIT):
        self._closed = False
        self._veg = None
        self._blocks = []              # все созданные блоки общей памяти
        self._views = []               # виды родителя на блоки — отпустить до закрытия
        self.procs = []
        self.pipes = []
        self._host = get_host()
        try:
            self._open(max_w, max_h, workers, spin_limit)
        except BaseException:
            self.close()
            raise

    def _new_block(self, size):
        blk = self._host.shm_create(max(int(size), 1))
        self._blocks.append(blk)
        return blk

    def _open(self, max_w, max_h, workers, spin_limit):
        host = self._host
        self.workers = workers
        self.spin_limit = spin_limit
        max_cw, max_ch = max_w // 2, max_h // 2
        self.max_sizes = (max_w * max_h, max_cw * max_ch, max_cw * max_ch)
        self.shms = []; self.shm_names = []
        for sz in self.max_sizes:
            shm = self._new_block(max(sz, 1))
            self.shms.append(shm); self.shm_names.append(shm.name)
        self.ref_frame_size = max_w * max_h + 2 * (max_cw * max_ch)
        self.ref_slots = []; self.ref_shm_names = []
        for _ in range(MAX_REF_SLOTS):
            shm = self._new_block(max(self.ref_frame_size, 1))
            self.ref_slots.append(shm); self.ref_shm_names.append(shm.name)
        max_mb = ((max_w + 15) // 16) * ((max_h + 15) // 16)
        # Сегмента упакованных описаний больше нет: эмиссия удалена, воркер
        # читает всё из слота коэффициентов и fm. Было max_mb * 4096 байт —
        # около 33 МБ общей памяти на 1080p.
        # СЛОТ КОЭФФИЦИЕНТОВ в общей памяти: разборщик пишет сюда, рабочие
        # процессы читают отсюда же. Одна форма сырья, одно место — ради этого
        # весь срез и делается.
        self.coeff_shm = self._new_block(2 * _CS.SLOT * max_mb)
        self.coeff_dc_shm = self._new_block(2 * 16 * max_mb)
        # Поля макроблока (commit_mb) — в общей памяти, раскладка из layout.py.
        self.fm_shm = self._new_block(_FMB.FrameMB.segment_size(max_mb))
        self.fm_max_mb = max_mb
        self.grid_avail_shm = self._new_block(max(max_mb, 1))
        self.grid_intra_shm = self._new_block(max(max_mb, 1))
        self.grid_slice_shm = self._new_block(max(max_mb * 4, 4))
        # Таблицы для фазы фильтрации (те же процессы обслуживают обе фазы).
        max_n = ((max_w + 15) // 16) * ((max_h + 15) // 16)
        max_n4 = (max_w // 4) * (max_h // 4)
        dbk_spec = [max_n, max_n, max_n * 4, max_n * 4, max_n * 4, max_n, max_n,
                    max_n4, max_n4, max_n4 * 4, max_n4 * 4, max_n4 * 4,
                    max_n4 * 4, max_n4 * 4, max_n4 * 4]
        self.dbk_arrs = [self._new_block(max(s, 4))
                         for s in dbk_spec]
        max_mbh = (max_h + 15) // 16
        # СЧЁТЧИКИ ПРОГРЕССА — БЕЗ ЛОКОВ.
        #
        # У каждого счётчика ровно ОДИН писатель (парсер для своего, воркер для
        # своей строки), значения растут МОНОТОННО, а запись выровненного
        # четырёхбайтового целого атомарна. Читатель ждёт «значение >= порога»,
        # поэтому увидеть старое значение безопасно: он просто подождёт ещё.
        #
        # Лок здесь ничего не защищал, зато создавал очередь: шестнадцать
        # процессов спинят на чтении, каждое чтение берёт семафор. Замер на
        # кадре 1080p: 5.6 мс без спиннеров против 71 мс с шестнадцатью.
        # На Windows межпроцессный лок — объект ядра, там ещё дороже.
        self._prog_shm = self._new_block(max(3 * max_mbh * 4, 4))
        _pv = memoryview(self._prog_shm.buf).cast('i')
        self.dbk_progress = _pv[0:max_mbh]
        self.progress_parse = _pv[max_mbh:2 * max_mbh]
        self.progress_recon = _pv[2 * max_mbh:3 * max_mbh]
        self._views += [self.dbk_progress, self.progress_parse, self.progress_recon, _pv]
        self.next_row = host.shared_ints(1)
        self.mb_offset = host.shared_ints(max_mb)
        self.cond = host.condition()
        self.generation = host.shared_ints(1)
        self.gen_cond = host.condition()
        self.done_count = host.shared_ints(1)
        self.done_cond = host.condition()
        self.ctrl = host.shared_ints(1)
        for wid in range(workers):
            recv, send = host.pipe()
            self.pipes.append(send)
            p = host.process_start(_worker, (
                _L.LAYOUT_ID,          # воркер сверит со своей раскладкой
                wid, self.shm_names, self.ref_shm_names,
                (self.coeff_shm.name, self.coeff_dc_shm.name,
                 self.fm_shm.name, self.fm_max_mb),
                (self.grid_avail_shm.name, self.grid_intra_shm.name, self.grid_slice_shm.name),
                [a.name for a in self.dbk_arrs],
                # счётчики прогресса живут в общей памяти без локов; передаём
                # ИМЯ сегмента и число строк — воркер откроет и сделает свои
                # представления сам. Представление памяти через границу
                # процесса не передаётся, а имя — обычная строка.
                (self._prog_shm.name, max_mbh), recv,
                self.next_row, self.mb_offset,
                self.cond, self.generation, self.gen_cond, self.done_count,
                self.done_cond, self.ctrl, self.spin_limit))
            self.procs.append(p)

    def reconstruct_pipelined(self, sd, parse_iter, prefilled=False, keep_in_shm=False):
        """Сборка по готовому потоку макроблоков — обёртка над сопрограммой."""
        co = self._pipe(sd, prefilled, keep_in_shm)
        next(co)
        for item in parse_iter:
            co.send(item)
        self.pipeline_close(co)

    def pipeline_open(self, sd, keep_in_shm=False):
        """КОНВЕЙЕР: запустить воркеров ДО разбора. Дальше разборщик отдаёт
        макроблоки по одному через co.send((вид, описание, адрес)) — ровно по мере
        разбора, — а воркеры собирают строки, как только те готовы."""
        co = self._pipe(sd, False, keep_in_shm)
        next(co)
        return co

    @staticmethod
    def pipeline_close(co):
        try:
            co.send(None)
        except StopIteration:
            pass

    def _pipe(self, sd, prefilled, keep_in_shm):
        """parse_iter — генератор, выдающий (kind, mbd, mb_addr) ПО ХОДУ парсинга.
        Родитель пакует MB в shm, двигает progress_parse. Воркеры реконструируют волной.
        Пишет результат в sd.pic. deblock — снаружи (отдельный проход)."""
        w, h, cw, ch = sd.pic.w, sd.pic.h, sd.pic.cw, sd.pic.ch
        mbw = sd.mbW; mbh = (h + 15) // 16
        sizes = (w * h, cw * ch, cw * ch)
        # залить текущий кадр в shm
        # Плоскости кадра — прямым присваиванием, без bytes().
        #
        # `bytes(x)` создаёт ПОЛНУЮ КОПИЮ, которая тут же копируется второй раз
        # в буфер. Для плоскости 1080p это 1.08 мс вместо 0.17 — шестикратная
        # лишняя работа на ровном месте. Приёмник поддерживает буферный
        # протокол, промежуточный объект ему не нужен.

        self.shms[0].buf[:sizes[0]] = sd.pic.Y
        self.shms[1].buf[:sizes[1]] = sd.pic.Cb
        self.shms[2].buf[:sizes[2]] = sd.pic.Cr
        # референсы в слоты
        ref_slot_map = {}; ref_meta = {}; slot_i = 0
        for r in sd.list0 + sd.list1:
            if r is None or getattr(r, "pic", None) is None:
                continue
            if r.uid in ref_slot_map:
                continue
            p = r.pic
            ysz = p.w * p.h; csz = p.cw * p.ch
            buf = self.ref_slots[slot_i].buf
            buf[:ysz] = p.Y
            buf[ysz:ysz + csz] = p.Cb
            buf[ysz + csz:ysz + 2 * csz] = p.Cr
            ref_slot_map[r.uid] = slot_i
            ref_meta[r.uid] = (p.w, p.h, p.cw, p.ch, p.poc, getattr(r, "lt", False))
            slot_i += 1
        # Бюджет кадра делится между воркерами волны. Воркеры живут ОДНОВРЕМЕННО
        # → кортизол (память) делится на N. Серотонин тоже делится: работа кадра
        # раздаётся динамически по строкам, доли равные. Суммарный бюджет НЕ
        # растёт от числа воркеров.
        share = H._dc.asdict(sd.limits)
        share["cortisol_ceiling"] = max(sd.limits.cortisol_ceiling // self.workers, 1)
        share["serotonin_base"] = max(sd.limits.serotonin_base // self.workers, 1)
        ctx = _ReconCtxShm(sd, ref_slot_map, ref_meta, limits_share=share)
        # сброс синхронизации
        self.next_row[0] = 0
        for i in range(mbh):
            self.progress_parse[i] = 0
            self.progress_recon[i] = 0
        for i in range(mbw * mbh):
            self.mb_offset[i] = -1
        self.done_count[0] = 0
        nmb = mbw * mbh
        ga = self.grid_avail_shm.buf; gi = self.grid_intra_shm.buf
        gs = self.grid_slice_shm.buf.cast('i')
        # Grid-метаданные (доступность соседей) должны быть видны воркерам.
        # Два случая:
        #  - КОНВЕЙЕР: парсер ещё работает и заполнит grid по ходу → обнуляем;
        #  - ПАРСИНГ УЖЕ ЗАВЕРШЁН (готовый список MB): grid уже посчитан в sd —
        #    его надо СКОПИРОВАТЬ, иначе воркер увидит нули и упадёт на intra
        #    («режим N без доступных соседей»).
        src_avail = sd.mb_avail; src_intra = sd.mb_intra; src_slice = sd.mb_slice
        if prefilled:
            # Одним присваиванием среза, а не питоновским циклом по 8160
            # макроблокам: замер показал 19 мс на слайс на пути родителя.
            ga[:nmb] = src_avail[:nmb]; gi[:nmb] = src_intra[:nmb]
            gs[:nmb] = _array_i(src_slice[:nmb])
        else:
            # КОНВЕЙЕР: кадр ещё разбирается, и сетки будут заполняться ПО ХОДУ.
            # Копируем то, что уже известно (парсер мог успеть пройти часть), а
            # дальше парсер пишет СЮДА ЖЕ: ниже мы подменяем ему массивы на
            # общие, и его записи сразу видны воркерам.
            #
            # Раньше здесь стояло обнуление, и воркер видел «соседей нет» —
            # внутрикадровое предсказание падало с «режим N без доступных
            # соседей». Обнулять нельзя: доступность соседа это не то, что
            # можно узнать позже, это условие корректности прямо сейчас.
            # Одним присваиванием среза, а не питоновским циклом по 8160
            # макроблокам: замер показал 19 мс на слайс на пути родителя.
            ga[:nmb] = src_avail[:nmb]; gi[:nmb] = src_intra[:nmb]
            gs[:nmb] = _array_i(src_slice[:nmb])
        sd.mb_avail = ga[:nmb]
        # СЛОТ в общую память. Сейчас разбор кадра УЖЕ завершён к этому месту,
        # поэтому числа приходится перенести — одним куском, без обхода.
        #
        # Это не то, к чему идём: цель в том, чтобы разборщик писал сюда сразу,
        # и переноса не было вовсе. Но даже так это одно копирование 6 МБ
        # (около 2 мс) вместо обхода 2.8 миллионов чисел с упаковкой в списки
        # (349 мс). Копия уйдёт, когда разбор начнёт идти вперемешку с волной.
        cmv = memoryview(self.coeff_shm.buf).cast('h')
        cmv[:len(sd.coeff)] = sd.coeff
        cmv.release()
        dmv = memoryview(self.coeff_dc_shm.buf).cast('h')
        dmv[:len(sd.coeff_luma_dc)] = sd.coeff_luma_dc
        dmv.release()
        # Поля макроблока переносятся ТОЛЬКО для готового списка. В конвейере
        # воркер читает поля лишь своего макроблока, а они пишутся в общую
        # память по ходу, через commit_mb. Перенос всех полей (около 16 МБ на
        # кадр 1080p с местом под партиции) был бы чистой потерей: 19 мс на
        # запуск и 10 на возврат, каждый слайс.
        if prefilled:
            fv = _FMB.FrameMB.over_shm(self.fm_shm.buf, nmb, self.fm_max_mb)
            sd.fm.copy_into(fv, _FMB.WAVE_FIELDS)
            fv.release()
        # КОНВЕЙЕР: разбор ещё идёт, и всё, что он запишет дальше, воркеры обязаны
        # увидеть сразу. Перенос одним куском выше дал только уже известное; дальше
        # разборщик пишет ПРЯМО в общую память — подменяем ему массивы, как это уже
        # делается с сетками доступности. Живыми должны быть ровно те данные,
        # которые сборка читает и которые разбор меняет по ходу: слот
        # коэффициентов, поля макроблока (fm) и плоскости картинки — в них PCM
        # пишет сырые пиксели прямо при разборе. Без подмены плоскостей PCM,
        # разобранный после старта, не попал бы в общий кадр, а обратный перенос
        # в конце затёр бы его — тихая порча.
        live = None
        if not prefilled:
            live = {
                "coeff": sd.coeff, "coeff_luma_dc": sd.coeff_luma_dc, "fm": sd.fm,
                "Y": sd.pic.Y, "Cb": sd.pic.Cb, "Cr": sd.pic.Cr,
            }
            # Срез от вида — НОВЫЙ вид; исходный (после cast) тоже держит
            # сегмент. Храним оба, освобождаем оба — иначе BufferError.
            live["_cmv"] = memoryview(self.coeff_shm.buf).cast('h')
            live["_dmv"] = memoryview(self.coeff_dc_shm.buf).cast('h')
            sd.coeff = live["_cmv"][:len(live["coeff"])]
            sd.coeff_luma_dc = live["_dmv"][:len(live["coeff_luma_dc"])]
            sd.csink.mv = sd.coeff
            sd.dcsink.mv = sd.coeff_luma_dc
            sd.fm = _FMB.FrameMB.over_shm(self.fm_shm.buf, nmb, self.fm_max_mb)
            sd.pic.Y = self.shms[0].buf[:sizes[0]]
            sd.pic.Cb = self.shms[1].buf[:sizes[1]]
            sd.pic.Cr = self.shms[2].buf[:sizes[2]]
        sd.mb_intra = gi[:nmb]
        sd.mb_slice = gs
        # разбудить воркеров (они возьмут ctx из pipe и начнут ждать progress_parse)
        with self.gen_cond:
            self.generation[0] += 1
            self.gen_cond.notify_all()
        for pipe in self.pipes:
            pipe.send(("recon", (ctx, sizes, mbw, mbh)))
        # ДИРИЖЁР: парсим и выкладываем MB в shm по ходу
        cur_row = 0
        since_notify = 0
        last_x = -1
        mb_lo = mb_hi = None             # диапазон макроблоков этого слайса
        try:
          while True:
            item = yield
            if item is None:
                break
            kind, mbd, mb_addr = item
            if mb_lo is None:
                mb_lo = mb_addr
            mb_hi = mb_addr
            y = mb_addr // mbw
            x = mb_addr % mbw
            # если перешли на новую строку — прошлую пометить DONE
            while cur_row < y:
                self.progress_parse[cur_row] = _ROW_DONE
                with self.cond:
                    self.cond.notify_all()
                cur_row += 1
            # ЭМИССИИ БОЛЬШЕ НЕТ: всё, что нужно сборке макроблока, уже лежит
            # в общей памяти (слот коэффициентов, fm). Воркеру передаётся лишь
            # вид макроблока — чтобы выбрать функцию сборки. Раньше здесь
            # каждый из 8160 макроблоков кадра упаковывался в байты.
            self.mb_offset[mb_addr] = _KC[kind]
            # прогресс парсинга строки y.
            #
            # ЗАПИСЬ идёт на каждом макроблоке — она дешёвая и нужна воркеру,
            # чтобы видеть, докуда можно ехать. А вот УВЕДОМЛЕНИЕ раз в
            # макроблок было ошибкой: межпроцессный `notify_all` под общим
            # условием — самая дорогая операция здесь, и шестнадцать воркеров
            # бьются на ней об один лок. На кадре 1080p это 8160 уведомлений.
            #
            # Будим раз в NOTIFY_EVERY блоков: воркер и так крутит спин, а
            # отставание в несколько блоков невидимо на фоне реконструкции.
            # Строки по-прежнему помечаются DONE отдельно (см. выше и ниже) —
            # так что «доехали до конца строки» воркер узнаёт сразу.
            self.progress_parse[y] = x + 1
            since_notify += 1
            if since_notify >= _NOTIFY_EVERY:
                since_notify = 0
                with self.cond:
                    self.cond.notify_all()
        finally:
          # Завершение — даже если разбор упал на середине слайса: воркеры
          # получают «строки готовы» и выходят, массивы возвращаются на место.
          # Без этого первый же сломанный поток оставил бы воркеров ждать вечно.
          self._pipe_finish(sd, prefilled, keep_in_shm, cur_row, mbh, nmb, sizes,
                            ga, gi, gs, src_avail, src_intra, src_slice, live,
                            mb_lo, mb_hi)

    def _pipe_finish(self, sd, prefilled, keep_in_shm, cur_row, mbh, nmb, sizes,
                     ga, gi, gs, src_avail, src_intra, src_slice, live,
                     mb_lo=None, mb_hi=None):
        while cur_row < mbh:
            self.progress_parse[cur_row] = _ROW_DONE
            with self.cond:
                self.cond.notify_all()
            cur_row += 1
        # дождаться воркеров
        with self.done_cond:
            while self.done_count[0] < self.workers:
                self.done_cond.wait(timeout=10.0)
        # освободить все memoryview родителя на shm (иначе BufferError при close)
        # Освобождаем memoryview на shm (иначе BufferError при close), но sd отдаём
        # ИСХОДНЫЕ массивы: следом идёт деблокинг, он читает mb_avail/mb_intra/mb_slice.
        # В конвейерном режиме парсер писал grid в shm — переносим значения обратно.
        if not prefilled:
            src_avail[:nmb] = ga[:nmb]; src_intra[:nmb] = gi[:nmb]
            src_slice[:nmb] = gs[:nmb].tolist()
        sd.mb_avail = src_avail
        sd.mb_intra = src_intra
        gs.release()
        sd.mb_slice = src_slice
        ga = gi = None
        # Забрать результат. Если следом идёт фильтрация В ЭТОМ ЖЕ буфере
        # (keep_in_shm), кадр не трогаем — она отработает по нему и вернёт сама.
        # Так экономятся две копии кадра за проход.
        if live is not None:
            # Значения — обратно в исходные массивы, виды на общую память —
            # освободить. Картинка тоже возвращается к своим плоскостям: она
            # станет опорным кадром, а общий буфер переиспользуется следующим.
            # Коэффициенты обратно НЕ копируются: их читают только функции
            # сборки (в конвейере они работают в воркерах) и однопроходные пути,
            # которые в конвейере не участвуют. 6 МБ на слайс — зря.
            # Обратно — только макроблоки ЭТОГО слайса: только их поля и
            # записаны в общую память.
            if mb_lo is not None:
                sd.fm.copy_range(live["fm"], mb_lo, mb_hi + 1,
                                 _FMB.SCALAR_FIELDS_BACK)
            for v in (sd.coeff, sd.coeff_luma_dc, live["_cmv"], live["_dmv"]):
                v.release()
            sd.fm.release()
            for k in ("Y", "Cb", "Cr"):
                getattr(sd.pic, k).release()
            sd.coeff, sd.coeff_luma_dc, sd.fm = live["coeff"], live["coeff_luma_dc"], live["fm"]
            sd.csink.mv = sd.coeff
            sd.dcsink.mv = sd.coeff_luma_dc
            sd.pic.Y, sd.pic.Cb, sd.pic.Cr = live["Y"], live["Cb"], live["Cr"]
        if not keep_in_shm:
            sd.pic.Y[:] = self.shms[0].buf[:sizes[0]]
            sd.pic.Cb[:] = self.shms[1].buf[:sizes[1]]
            sd.pic.Cr[:] = self.shms[2].buf[:sizes[2]]

    def deblock(self, sd):
        """ФАЗА ФИЛЬТРАЦИИ теми же процессами. Кадр уже в общей памяти после сборки —
        фильтруем на месте и возвращаем результат в sd.pic."""
        pic = sd.pic
        mbW, mbH = sd.mbW, sd.mbH
        n = mbW * mbH; n4 = sd.W4 * ((pic.h + 3) // 4)
        ysz = pic.w * pic.h; csz = pic.cw * pic.ch
        a = self.dbk_arrs
        a[0].buf[:n] = sd.mb_avail[:n]
        a[1].buf[:n] = sd.mb_ddf[:n]
        # Срезами, а не циклами по элементам: здесь было ~800 тыс. поэлементных
        # присваиваний на кадр 1080p — последовательно, на критическом пути.
        for shm, srcarr in ((a[2], sd.mb_ao), (a[3], sd.mb_bo), (a[4], sd.mb_slice)):
            v = shm.buf.cast('i')
            v[:n] = _array_i(srcarr[:n])
            v.release()
        a[5].buf[:n] = sd.mb_qp[:n]
        a[6].buf[:n] = sd.mb_tr8[:n]
        a[7].buf[:n4] = sd.nz4[:n4]
        a[8].buf[:n4] = sd.intra4[:n4]
        for shm, srcarr in ((a[9], sd.mvx4), (a[10], sd.mvy4), (a[11], sd.refid4),
                            (a[12], getattr(sd, "mvx4_l1", None)),
                            (a[13], getattr(sd, "mvy4_l1", None)),
                            (a[14], getattr(sd, "refid4_l1", None))):
            v = shm.buf.cast('i')
            if srcarr is None:
                v[:n4] = _array_i([-1]) * n4
            else:
                v[:n4] = _array_i(srcarr[:n4])
            v.release()
        meta = {"mbW": mbW, "mbH": mbH, "W4": sd.W4, "n": n, "n4": n4,
                "ysz": ysz, "csz": csz, "w": pic.w, "h": pic.h,
                "cw": pic.cw, "ch": pic.ch, "pps": sd.pps,
                "is_b": bool(getattr(sd, "_is_b_slice", False))}
        self.next_row[0] = 0
        for i in range(mbH):
            self.dbk_progress[i] = 0
        self.done_count[0] = 0
        with self.gen_cond:
            self.generation[0] += 1
            self.gen_cond.notify_all()
        for p in self.pipes:
            p.send(("deblock", meta))
        with self.done_cond:
            while self.done_count[0] < self.workers:
                self.done_cond.wait(timeout=30.0)
        pic.Y[:] = self.shms[0].buf[:ysz]
        pic.Cb[:] = self.shms[1].buf[:csz]
        pic.Cr[:] = self.shms[2].buf[:csz]

    def close(self):
        """Остановить воркеров и уничтожить общую память. Повторный вызов безвреден.
        Работает и на недостроенном пуле (сбой в конструкторе)."""
        if self._closed:
            return
        self._closed = True
        veg, self._veg = self._veg, None
        if veg is not None:             # кортизол за процессы — вниз при закрытии пула
            veg[0].release(veg[1])
        err = None
        if getattr(self, "gen_cond", None) is not None and getattr(self, "ctrl", None) is not None:
            with self.gen_cond:
                self.ctrl[0] = -1
                self.generation[0] += 1
                self.gen_cond.notify_all()
        # Остановку воркеры видят по ctrl < 0; каналы только закрываются.
        for pipe in self.pipes:
            pipe.close()
        for p in self.procs:
            p.join(5.0)
            if p.is_alive():
                p.terminate()
                p.join(5.0)
        # Сначала отпустить виды родителя на общую память: пока жив хоть один,
        # блок не закрыть.
        for v in self._views:
            v.release()
        self._views = []
        for blk in self._blocks:
            for op in (blk.close, blk.unlink):
                try:
                    op()
                except OSError as e:
                    err = err or e
        self._blocks = []
        if err is not None:
            raise H.DecodeError("wave pool shutdown failed: %s" % err) from err
