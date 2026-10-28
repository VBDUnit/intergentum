# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.safety.policy — политика извлечения и отчёт.

ExtractionPolicy — явный объект, дефолт максимально строгий (аналог tar
filter='data', но свой и жёстче). Это правила о поступках, а не пороги размера:
объём и число членов стережёт вегетативный организм.

Две группы решений:
  * что делать с типами членов (симлинк/хардлинк/device/fifo/socket/setuid);
  * как реагировать на битость (on_corrupt: raise / skip_member / keep_broken).

Нарушение несёт UnsafeMember (побег/тип/имя) — отдельный тип от вегетативной
паники и от CorruptArchive.
"""

from dataclasses import dataclass, field

from ..exceptions import UnsafeMember
from .path_policy import scan_name, resolve_within


# --- тип члена (форматы отдают сюда, что за сущность извлекается) -----------

class MemberKind:
    """Виды членов. tar/rar/zip умеют не только обычные файлы — и часть из них
    небезопасна для слепого извлечения."""
    FILE = "file"
    DIR = "dir"
    SYMLINK = "symlink"
    HARDLINK = "hardlink"
    DEVICE = "device"     # char/block device-нода
    FIFO = "fifo"
    SOCKET = "socket"


# небезопасные для извлечения типы — в параноик-дефолте отвергаются целиком
_UNSAFE_KINDS = frozenset([
    MemberKind.DEVICE, MemberKind.FIFO, MemberKind.SOCKET,
])


# --- режимы толерантности к битому --------------------------------

class OnCorrupt:
    RAISE = "raise"              # дефолт: любая битость → CorruptArchive
    SKIP_MEMBER = "skip_member"  # пропустить битый член, остальные извлечь
    KEEP_BROKEN = "keep_broken"  # частично декодированное на диск, пометить .partial


_ON_CORRUPT_VALID = frozenset([
    OnCorrupt.RAISE, OnCorrupt.SKIP_MEMBER, OnCorrupt.KEEP_BROKEN])


@dataclass
class ExtractionPolicy:
    """Параноик по умолчанию. Каждое ослабление — осознанный явный выбор."""

    # --- типы членов ---
    allow_symlinks: bool = False        # симлинки: не создаём, не следуем
    allow_hardlinks: bool = False       # хардлинки: только на уже-извлечённые внутри
    allow_special: bool = False         # device/fifo/socket
    allow_setuid: bool = False          # биты setuid/setgid/sticky

    # --- имена ---
    # (санитизация имён всегда жёсткая, см. path_policy; тут только режим коллизий)
    reject_unicode_collisions: bool = True

    # --- битость ---
    on_corrupt: str = OnCorrupt.RAISE

    def __post_init__(self):
        if self.on_corrupt not in _ON_CORRUPT_VALID:
            raise ValueError(
                "on_corrupt must be one of {0}, got {1!r}".format(
                    sorted(_ON_CORRUPT_VALID), self.on_corrupt))

    # -------- проверка типа члена --------

    def check_kind(self, member_name, kind, setuid=False):
        """Отвергнуть небезопасный тип члена согласно политике. Жёсткая стена."""
        if kind in _UNSAFE_KINDS and not self.allow_special:
            raise UnsafeMember(member_name, "unsafe_type",
                               "member type {0} is forbidden by policy".format(kind))
        if kind == MemberKind.SYMLINK and not self.allow_symlinks:
            raise UnsafeMember(member_name, "symlink",
                               "symlinks are forbidden by policy")
        if kind == MemberKind.HARDLINK and not self.allow_hardlinks:
            raise UnsafeMember(member_name, "hardlink",
                               "hardlinks are forbidden by policy")
        if setuid and not self.allow_setuid:
            raise UnsafeMember(member_name, "setuid",
                               "setuid/setgid/sticky bits are forbidden by policy")

    def safe_name(self, raw_name):
        """Прогнать сырое имя через жёсткую санитизацию (path_policy)."""
        return scan_name(raw_name, self)

    def resolve(self, target_dir, safe_relname):
        """Финальный realpath-чек против реальной цели."""
        return resolve_within(target_dir, safe_relname)


# --- отчёт извлечения: отчёт вместо тишины ---------------------------------

@dataclass
class ExtractReport:
    """Результат extractall(). Молча проглотить битый/небезопасный член нельзя ни
    в одном режиме — всё попадает в один из списков."""
    extracted: list = field(default_factory=list)   # успешно извлечённые имена
    skipped: list = field(default_factory=list)      # пропущенные (skip_member)
    broken: list = field(default_factory=list)       # частичные (.partial, keep_broken)
    unsafe: list = field(default_factory=list)       # (имя, причина) отвергнутых

    def note_extracted(self, name):
        self.extracted.append(name)

    def note_skipped(self, name):
        self.skipped.append(name)

    def note_broken(self, name):
        self.broken.append(name)

    def note_unsafe(self, name, reason):
        self.unsafe.append((name, reason))

    @property
    def clean(self):
        """True, если не было ни битых, ни пропущенных, ни небезопасных."""
        return not (self.skipped or self.broken or self.unsafe)


def link_target_escapes(target, link_name=""):
    """Определить, ведёт ли цель ссылки ЗА ПРЕДЕЛЫ архива (симптом атаки).

    Возвращает True, если цель:
    - абсолютный путь (POSIX '/...' или Windows 'C:\\...', '\\\\...'),
    - выходит вверх за корень архива через '..' (с учётом расположения ссылки).

    Ссылка сама по себе не извлекается (материализация запрещена дефолтом), но
    этот флаг позволяет потребителю распознать вредоносный архив.
    """
    if not target:
        return False
    t = target.replace("\\", "/")
    # абсолютный POSIX
    if t.startswith("/"):
        return True
    # Windows-абсолютный: буква диска или UNC
    if len(t) >= 2 and t[1] == ":" and t[0].isalpha():
        return True
    if t.startswith("//"):
        return True
    # относительный: посчитать глубину с учётом папки, где лежит ссылка
    base_depth = link_name.replace("\\", "/").count("/")
    depth = base_depth
    for part in t.split("/"):
        if part == "" or part == ".":
            continue
        if part == "..":
            depth -= 1
            if depth < 0:
                return True
        else:
            depth += 1
    return False
