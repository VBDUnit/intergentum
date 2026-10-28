# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.extract — извлечение на диск: оба слоя safety в одном потоке.

Здесь впервые сходятся обе политики безопасности:
  * content_policy — активна при ЧТЕНИИ члена (CRC, LFH↔CD): битость/подмена →
    CorruptArchive. Работает и в память, и на диск;
  * path_policy — активна при ЗАПИСИ на диск: имя через scan_name → resolve_within,
    тип через check_kind. Побег/спец-имя/опасный тип → UnsafeMember.

Три режима толерантности к битому:
  * raise (дефолт) — любая битость → CorruptArchive, извлечение останавливается;
  * skip_member — битый член пропускается, остальные извлекаются, отчёт содержит его;
  * keep_broken — частично декодированное пишется как <имя>.partial, в broken-отчёт.

Объём извлечения не ограничивается порогами: распаковка каждого члена платит
стрессом организма архива (серотонин за произведённые байты, кортизол за живую
память), и бомба выгорает на нём.

Отчёт вместо тишины: extractall() возвращает ExtractReport(extracted, skipped,
broken, unsafe). Молча проглотить битый/небезопасный член нельзя ни в одном режиме.

Solid: если архив объявляет is_solid, битость отравляет хвост потока — члены после
точки порчи не отдаются молча, а идут в отчёт как пропущенные или битые.
"""

import os

from ..safety import (
    ExtractionPolicy, OnCorrupt, MemberKind, ExtractReport,
    find_collisions,
)
from ..safety.path_policy import scan_name, resolve_within
from ..host import get_host
from ..exceptions import (
    CorruptArchive, UnsafeMember, VegetativePanic,
)

_WRITE_CHUNK = 1 << 16


def extract_all(archive, dest, policy=None):
    """Извлечь все члены archive в каталог dest под политикой policy.

    Возвращает ExtractReport. Объём и число членов стережёт организм archive;
    политика запрещает опасные поступки (побег из каталога, ссылки, спецтипы).
    """
    if policy is None:
        policy = ExtractionPolicy()
    report = ExtractReport()
    is_solid = getattr(archive, "is_solid", False)

    host = get_host()
    host.make_dirs(dest)
    dest_real = host.real_path(dest)

    entries = list(archive.iter_entries())

    # предварительная проверка коллизий имён по всему набору: два «разных»
    # члена, схлопывающихся в один файл на диске → отказ (в strict-политике).
    _check_name_collisions(entries, policy, report, archive.creature)

    extracted_dirs = set()
    poisoned = False        # для солида: после порчи хвост folder'а «отравлен»

    for entry in entries:
        name = entry.name
        try:
            # 1) санитизация имени (path_policy) — жёсткая стена
            safe_rel = scan_name(name, policy)

            # 2) тип члена (симлинк/device/... — отвергаются по умолчанию)
            policy.check_kind(name, entry.kind,
                              setuid=getattr(entry, "setuid", False))

            # 3) каталог — просто создаём
            if entry.is_dir or entry.kind == MemberKind.DIR:
                dpath = resolve_within(dest_real, safe_rel, host)
                host.make_dirs(dpath)
                extracted_dirs.add(dpath)
                report.note_extracted(name)
                continue

            # 4) солид + уже отравлено: хвост folder'а после порчи нельзя
            # тихо отдавать — это молчаливая подмена данных
            if is_solid and poisoned:
                if policy.on_corrupt == OnCorrupt.KEEP_BROKEN:
                    report.note_broken(name)
                else:
                    report.note_skipped(name)
                continue

            # 5) финальный realpath-чек и запись потоком
            target = resolve_within(dest_real, safe_rel, host)
            host.make_dirs(os.path.dirname(target) or dest_real)
            _write_member(host, archive, entry, target, policy, report)

        except UnsafeMember as e:
            # попытка подмены пути — в отчёт, извлечение продолжаем
            report.note_unsafe(name, e.reason)
        except CorruptArchive:
            # битые данные — реакция по on_corrupt
            poisoned = poisoned or is_solid
            if policy.on_corrupt == OnCorrupt.RAISE:
                raise
            elif policy.on_corrupt == OnCorrupt.SKIP_MEMBER:
                report.note_skipped(name)
            else:  # KEEP_BROKEN — частичное уже помечено внутри _write_member
                report.note_broken(name)
        except VegetativePanic:
            # бомба — всплывает наверх, толерантность её не глушит
            raise

    return report


def extract_member(archive, name, dest, policy=None):
    """Извлечь один член name в dest. Возвращает путь записанного файла."""
    if policy is None:
        policy = ExtractionPolicy()
    host = get_host()
    host.make_dirs(dest)
    dest_real = host.real_path(dest)

    entry = archive._find_entry(name)
    safe_rel = scan_name(name, policy)
    policy.check_kind(name, entry.kind, setuid=getattr(entry, "setuid", False))
    if entry.is_dir or entry.kind == MemberKind.DIR:
        dpath = resolve_within(dest_real, safe_rel, host)
        host.make_dirs(dpath)
        return dpath
    target = resolve_within(dest_real, safe_rel, host)
    host.make_dirs(os.path.dirname(target) or dest_real)
    report = ExtractReport()
    _write_member(host, archive, entry, target, policy, report)
    return target


# ---- внутреннее ----

def _write_member(host, archive, entry, target, policy, report):
    """Записать один член потоково. content-проверки (CRC) и стресс живут в потоке
    члена; здесь — режим keep_broken при битости."""
    name = entry.name
    tmp = target + ".partial"
    try:
        with archive.open_member(name) as m:
            out = host.open_write(tmp)
            try:
                gen = m.chunks(_WRITE_CHUNK)
                while True:
                    try:
                        chunk = next(gen)
                    except StopIteration:
                        break
                    except CorruptArchive:
                        # битость в середине потока (например CRC на finalize или
                        # ошибка декодера). keep_broken — оставить частичное .partial.
                        if policy.on_corrupt == OnCorrupt.KEEP_BROKEN:
                            report.note_broken(name)
                            return
                        raise
                    out.write(chunk)
            finally:
                out.close()
    except BaseException:
        # при любой ошибке не оставляем .partial под финальным именем
        host.remove(tmp)
        raise

    # успех — переименовать .partial → финальное имя атомарно
    host.replace(tmp, target)
    report.note_extracted(name)


def _check_name_collisions(entries, policy, report, creature):
    if not policy.reject_unicode_collisions:
        return
    creature.stress(1, "name-collisions")
    creature.stress(len(entries) >> 2, "name-collisions")
    safe_names = []
    for e in entries:
        try:
            safe_names.append(scan_name(e.name, policy))
        except UnsafeMember:
            pass    # небезопасные имена и так не будут записаны, из коллизий убираем
    groups = find_collisions(safe_names)
    if groups:
        # коллизия имён = потенциальная молчаливая перезапись → отказ (strict)
        raise UnsafeMember(
            groups[0][0], "name_collision",
            "names collide on disk: {0}".format(groups[0]))

