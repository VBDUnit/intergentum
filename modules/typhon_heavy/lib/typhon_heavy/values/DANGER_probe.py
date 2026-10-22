# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
ОДНОРАЗОВЫЙ тип-пробник для проверки механизма чтения/записи членов по белым спискам.

ВНИМАНИЕ: это строительные леса. В ПРОДЕ ВЫКЛЮЧЕН флагом config.EXPOSE_PROBE (по умолчанию False) —
имя `probe` в языке не экспонируется. Оставлен (а не удалён), потому что probe — единственный объект с
ЗАПИСЫВАЕМЫМ членом, и без него языковой путь записи члена (`obj.attr = x`) остался бы без покрытия.
Связан с:
  - условной регистрацией PROBE в typhon_heavy/builtins/__init__.py (is_module/get_module по флагу);
  - делегированием в typhon_heavy/values/DANGER_methods.py (member_read_lookup / member_write_lookup);
  - веткой в typhon_heavy/values/DANGER_ops.py (type_name).
Прямые тесты ops.resolve_member_* строят Probe() руками и работают БЕЗ флага; языковые тесты
(`run('probe.a')`) включают config.EXPOSE_PROBE.

Назначение: дать в язык объект `probe` с членами a/b/c, где ЧИТАТЬ можно все три (a, b, c), а ПИСАТЬ —
только a и b (c в белом списке записи нет → запись в c должна давать чистую ошибку). На нём
проверяется, что чтение/запись членов идут строго по белым спискам и берут стресс.
"""

from ..errors import TyphonError, ErrorKind


class Probe:
    __slots__ = ("a", "b", "c")

    def __init__(self):
        self.a = 1
        self.b = 2
        self.c = 3


PROBE = Probe()                      # singleton; в языке доступен под именем `probe`


def is_probe(v):
    return isinstance(v, Probe)


# ── геттеры: (serotonin, value) -> результат; берут стресс за чтение ──
def _get_a(serotonin, p):
    serotonin.stress(1)
    return p.a


def _get_b(serotonin, p):
    serotonin.stress(1)
    return p.b


def _get_c(serotonin, p):
    serotonin.stress(1)
    return p.c


# ── сеттеры: (serotonin, value, new) -> None; берут стресс за запись ──
def _set_a(serotonin, p, new):
    serotonin.stress(1)
    p.a = new


def _set_b(serotonin, p, new):
    serotonin.stress(1)
    p.b = new


_READ = {"a": _get_a, "b": _get_b, "c": _get_c}     # читать можно a/b/c
_WRITE = {"a": _set_a, "b": _set_b}                  # писать можно только a/b; c — нельзя


def member_read_lookup(value, name):
    """Связанный геттер (serotonin) -> результат, или None если члена нет в списке чтения."""
    impl = _READ.get(name)
    if impl is None:
        return None
    return lambda serotonin: impl(serotonin, value)


def member_write_lookup(value, name):
    """Связанный сеттер (serotonin, new) -> None, или None если члена нет в списке записи."""
    impl = _WRITE.get(name)
    if impl is None:
        return None
    return lambda serotonin, new: impl(serotonin, value, new)
