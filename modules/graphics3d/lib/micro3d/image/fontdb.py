# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.fontdb — индекс системных шрифтов: какие файлы шрифтов установлены и какой из них —
«Arial, жирный» (АРХ_ШРИФТЫ §2.3, §3 п.5). Перенос `_fontdb.py` microimg (код Дмитрия); индекс —
ОБЪЕКТ (`SystemFontIndex`, его держит `FontLibrary`), не модульный глобал (ARCHITECTURE п.9).

Обход папок, одинаковый на Windows, macOS и Linux (без реестра и fontconfig). Из каждого файла
читаются только каталог таблиц и `head`, `name`, `OS/2` (кусками, каждый оплачен до чтения), не
весь файл: у Linux с Noto и TeX 3000+ файлов шрифтов и полгигабайта.

Каждое касание файловой системы — через дверь (`core/host`): папки — `font_dirs()`, листинги —
`scan_dir()`, файлы — `open_file()`. Двери без этих методов — системных шрифтов нет.

Вегетативка (папку шрифтов мог наполнить кто угодно):
  * обход — своё существо: каждый уровень папок — общий уровень вложенности (бездонное дерево
    гибнет на экспоненте глубины); ссылки на ПАПКИ не обходятся (конец циклов), на файлы — да;
  * каждая запись — тик, страх числа записей и длины имени; только обычные файлы открываются;
  * проба каждого файла — своё маленькое существо: мусорный файл убивает только свою пробу
    («panicked» в `skipped`), сборку — только бездонная папка; гибель существа ВЫЗЫВАЮЩЕГО не
    глотается (КАНОН §28); вызывающий платит пошлину — тик за вызов и тик за файл.
"""
import struct

from ..core import host as _host
from ..core.errors import DecodeError, LimitExceededError, MalformedError, UnsupportedError
from ..core.limits import Homeostasis, Limits
from .sfnt import FontInfo, P_COLLECTION, P_TABLES, parse_name_table, parse_style

_EXTS = (".ttf", ".otf", ".ttc", ".otc")
#: проба файла — свой маленький разбор (§8): честно ~1–50 тыс. тиков и КБ; тяжело (name 500 КБ,
#: коллекция из 20) — ~1 млн тиков и МБ; свой запас — ×10
_PROBE_SEROTONIN = 10_000_000
_PROBE_CORTISOL = 64 * 1024 * 1024
_P_NAME_TABLE = 5_000_000        # таблица name: 1–50 КБ, тяжело ~500 КБ
_P_DIR_ENTRIES = 50_000          # файлов в папках шрифтов: 100–600, тяжело 3–5 тыс. (Linux)
_P_NAME_LEN = 2_560              # имя записи: ≤ 255 байт по ФС → ×10
_P_FAMILY_CHARS = 10_000         # имя семейства от вызывающего: 5–40 знаков, тяжело ~100 → ×100
_ENTRY_BYTES = 512               # хранимая запись папки, в опасную сторону


def norm(name):
    """Имя для сравнения: без регистра, пробелов, дефисов и подчёркиваний."""
    return "".join(ch for ch in name.lower() if ch not in " -_")


def _read_at(f, size, off, n, h):
    """Ровно n байт по смещению off в файле размера size: кортизол — первым."""
    if off < 0 or n < 0 or off + n > size:
        raise DecodeError("font: table outside the file")
    h.charge(n)
    b = f.read_at(off, n)
    if len(b) != n:
        raise DecodeError("font: the file is shorter than its directory")
    return b


def _probe_member(f, size, base, h):
    """Один SFNT в файле по смещению base → (вид, семейство, начертание, жирность, наклон, имена)
    или None, если контуров, которые мы рисуем, нет."""
    hdr = _read_at(f, size, base, 12, h)
    tag = hdr[:4]
    if tag not in (b"OTTO", b"\x00\x01\x00\x00", b"true"):
        raise DecodeError("font: not SFNT (%r)" % tag)
    num = struct.unpack_from(">H", hdr, 4)[0]
    h.strangeness(num, P_TABLES)
    rec = _read_at(f, size, base + 12, 16 * num, h)
    tables = {}
    for i in range(num):
        t = rec[16 * i:16 * i + 4].decode("latin-1")
        tables[t] = struct.unpack_from(">II", rec, 16 * i + 8)
    if "CFF " in tables:
        kind = "cff"
    elif "glyf" in tables and "loca" in tables:
        kind = "truetype"
    else:
        return None                                  # только CFF2, только растры …
    mac_style = 0
    if "head" in tables and tables["head"][1] >= 54:
        mac_style = struct.unpack_from(">H", _read_at(f, size, tables["head"][0], 54, h), 44)[0]
    os2 = None
    if "OS/2" in tables and tables["OS/2"][1] >= 64:
        os2 = _read_at(f, size, tables["OS/2"][0], 64, h)
    names = {}
    if "name" in tables:
        o, ln = tables["name"]
        h.strangeness(ln, _P_NAME_TABLE)
        names = parse_name_table(_read_at(f, size, o, ln, h), 0, ln, h)
    weight, italic = parse_style(os2, mac_style)
    return kind, names.get(16) or names.get(1) or "", names.get(17) or names.get(2) or "", weight, italic, names


def probe_file(path, h):
    """[(номер, вид, семейство, начертание, жирность, наклон, имена)] членов файла шрифта."""
    h.stress()
    f = _host.open_regular(path)
    out = []
    with h.scope(), f:                               # прочитанные куски — транзитны
        size = int(f.size)
        if size < 12:
            raise DecodeError("font: the file is shorter than the header")
        head = _read_at(f, size, 0, 12, h)
        if head[:4] == b"ttcf":
            n = struct.unpack_from(">I", head, 8)[0]
            h.strangeness(n, P_COLLECTION)
            offs = struct.unpack_from(">%dI" % n, _read_at(f, size, 12, 4 * n, h))
        else:
            offs = (0,)
        for i, base in enumerate(offs):
            h.stress()
            r = _probe_member(f, size, base, h)
            if r is not None:
                out.append((i,) + r)
    return out


def _have_files():
    return all(_host.host_has(m) for m in ("font_dirs", "scan_dir", "dir_mtime", "open_file"))


class SystemFontIndex:
    """Индекс установленных начертаний (лениво, перестраивается, когда меняется любая папка или
    файл шрифта: подпись — mtime папок, размер и mtime файлов)."""

    __slots__ = ("_sig", "_entries", "_skipped", "gen")

    def __init__(self):
        self._sig = None
        self._entries = ()
        self._skipped = ()
        self.gen = 0

    def __reduce__(self):
        return (SystemFontIndex, ())                 # индекс не путешествует: соберётся заново

    def forget(self):
        self._sig = None
        self._entries = ()
        self._skipped = ()
        self.gen += 1

    @property
    def skipped(self):
        return list(self._skipped)

    def entries(self, h, refresh=False):
        """Записи индекса [(FontInfo, ключи имён)]; пошлина вызывающего — тик за вызов, тик за файл."""
        h.stress()
        if not _have_files():
            return ()
        if not refresh and self._sig is not None and self._fresh(h):
            return self._entries
        return self._build(h)

    # ——— сборка ——————————————————————————————————————————————————————————————
    def _walk(self, dirs, hw):
        door = _host.get_host()
        files = []
        stats = {}
        sig = []
        n_entries = [0]

        def visit(d):
            mt = door.dir_mtime(d)
            if mt is None:
                return
            try:
                listing = door.scan_dir(d)
            except OSError:
                return
            sig.append((d, mt))
            kept = []
            for ent in listing:                      # каждая запись оплачена ДО хранения
                n_entries[0] += 1
                hw.stress()
                hw.strangeness(n_entries[0], _P_DIR_ENTRIES)
                hw.strangeness(len(ent[0]), _P_NAME_LEN)
                hw.charge(_ENTRY_BYTES)
                kept.append(ent)
            kept.sort(key=lambda e: e[0])            # детерминированный порядок
            for name, kind, size, mtime in kept:
                p = _host.path_module().join(d, name)
                if kind == "dir":
                    with hw.descend():               # §15: глубина — до спуска
                        visit(p)
                elif kind == "file" and name.lower().endswith(_EXTS):
                    files.append(p)
                    stats[p] = (d, name, int(size), int(mtime))
        for d in dirs:
            visit(d)
        return files, tuple(sig), stats

    def _build(self, h):
        hw = Homeostasis(Limits())                   # обход — работа над общим окружением: своё существо
        try:
            files, sig, stats = self._walk(list(_host.host_call("font_dirs", default=()) or ()), hw)
        except LimitExceededError as e:
            # сами папки абсурдны (бездонное дерево, поток записей): индекса нет — системные
            # семейства — отказ, пока папки не изменятся
            h.stress()
            self.forget()
            self._sig = (self._top_signature(), ())
            self._skipped = (("<font folders>", "panicked: %s: %s" % (type(e).__name__, e)),)
            return ()
        h.stress_amount(1 + len(files))              # пошлина вызывающего
        entries = []
        skipped = []
        for p in files:
            hp = Homeostasis(Limits(serotonin=_PROBE_SEROTONIN, cortisol=_PROBE_CORTISOL))
            try:
                members = probe_file(p, hp)
            except LimitExceededError as e:          # гибель ПРОБЫ этого файла — пропуск, громко
                skipped.append((p, "panicked: %s" % type(e).__name__))
                continue
            except (DecodeError, UnsupportedError, MalformedError, OSError, struct.error, IndexError,
                    UnicodeDecodeError) as e:
                skipped.append((p, str(e)[:120]))
                continue
            for (i, kind, family, style, weight, italic, names) in members:
                if not family:
                    continue
                info = FontInfo(family, style, weight, italic, p, i, kind, "")
                keys = frozenset(norm(n) for n in (family, names.get(1, ""), names.get(4, ""),
                                                   names.get(6, "")) if n)
                entries.append((info, keys))
        self.forget()
        self._sig = (sig, tuple((p,) + stats[p] for p in files))
        self._entries = tuple(entries)
        self._skipped = tuple(skipped)
        return self._entries

    @staticmethod
    def _top_signature():
        out = []
        door = _host.get_host()
        for d in _host.host_call("font_dirs", default=()) or ():
            mt = door.dir_mtime(d)
            if mt is not None:
                out.append((d, mt))
        return tuple(out)

    def _fresh(self, h):
        """Свежесть: каждая папка и каждый файл шрифта, что видел индекс, не изменились."""
        dirs, files = self._sig
        h.stress_amount(1 + len(dirs))
        door = _host.get_host()
        if not files:                                # сборка гибла — ждём изменения верхних папок
            return self._top_signature() == dirs
        for d, mt in dirs:
            if door.dir_mtime(d) != mt:
                return False
        by_dir = {}
        for _p, d, name, _size, _mt in files:
            by_dir.setdefault(d, set()).add(name)
        now = {}
        for d, want in by_dir.items():
            try:
                listing = door.scan_dir(d)
            except OSError:
                return False
            h.stress_amount(1 + len(listing) / 16.0)
            for name, kind, size, mtime in listing:
                if kind == "file" and name in want:
                    now[(d, name)] = (int(size), int(mtime))
        for _p, d, name, size, mt in files:
            if now.get((d, name)) != (size, mt):
                return False
        return True

    # ——— выбор ———————————————————————————————————————————————————————————————
    def find(self, family, bold, italic, h):
        """Лучшее установленное начертание для (семейство, жирный, курсив) → FontInfo или None.
        Полное или PostScript-имя — ровно это начертание; имя семейства — ближайшая жирность и
        нужный наклон; `missing` — чего в семействе нет (взято ближайшее, синтетики нет [Д])."""
        h.strangeness(len(family), _P_FAMILY_CHARS)
        h.stress_amount(1 + len(family) / 64.0)
        key = norm(family)
        ents = self.entries(h)
        want_w = 700 if bold else 400
        best = None
        for info, keys in ents:
            if key not in keys:
                continue
            exact = key != norm(info.family)         # совпало полное/PostScript-имя
            score = (0 if exact else 1,
                     0 if info.italic == bool(italic) or exact else 1,
                     0 if exact else abs(info.weight - want_w),
                     info.path, info.index)
            if best is None or score < best[0]:
                best = (score, info)
        if best is None:
            return None
        score, info = best
        miss = []
        if score[0] and bold and info.weight < 600:
            miss.append("bold")
        if score[0] and italic and not info.italic:
            miss.append("italic")
        return info._replace(missing="+".join(miss))
