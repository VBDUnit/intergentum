# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень файлов модуля по правилу включения и его сверка (арх 060 «Целостность»; ТЗ 1.13 §1 п.4).

Одна правда для ядра (кормит актами) и dev-инструмента `tools/module_hash.py` (кормит `open`): здесь только выбор
путей по правилу, хеш правила и сравнение перечней; файлов либа не читает, мира не знает. Пути — относительные,
с разделителем `/`, сравниваются без учёта регистра, выдаются в детерминированном порядке.

Правило включения: по умолчанию — исходники, данные поведения и бинари (`DEFAULT_INCLUDE`); всегда исключены
каталоги кешей и тестов и временные файлы (`ALWAYS_EXCLUDE_DIRS`, `ALWAYS_EXCLUDE_FILES`); `settings.toml` не входит
(настройки меняются без пересчёта). Модуль расширяет правило `hash_include` и сужает `hash_exclude` (шаблоны `*`/`?`
по относительному пути); строка правила входит в перечень под ключом `RULE_KEY`, поэтому подмена правила меняет
перечень. Хеш — md5: детектор случайных повреждений, не защита от атакующего (модель угроз 060) — не менять.
"""
import dataclasses
import hashlib

from kernel.lib import wildcards

__all__ = ('ALGORITHM', 'RULE_KEY', 'normalize', 'DEFAULT_INCLUDE', 'ALWAYS_EXCLUDE_DIRS', 'ALWAYS_EXCLUDE_FILES',
           'SETTINGS_FILE', 'PROTECTED_STORE_FILE', 'PROTECTED_LOCK_FILE', 'is_protected_store_file', 'IntegrityReport',
           'select', 'rule_digest', 'compare')

ALGORITHM = 'md5'
#: Ключ строки правила в перечне (в алфавит путей не входит — коллизия с файлом невозможна).
RULE_KEY = '[rule]'
SETTINGS_FILE = 'settings.toml'
DEFAULT_INCLUDE = ('*.py', '*.pyi', '*.toml', '*.yaml', '*.yml', '*.txt', '*.md', '*.json',
                   '*.so', '*.pyd', '*.dll', '*.dylib')
ALWAYS_EXCLUDE_DIRS = ('__pycache__', 'tests')
ALWAYS_EXCLUDE_FILES = ('*.pyc', '*.tmp', '*.log', '.DS_Store', 'Thumbs.db')
#: Файлы защищённых настроек модуля (ТЗ `TZ_kernel_protected_settings` §2.6): данные, не код — вне перечня всегда,
#: при любом правиле, как `settings.toml`. `settings.bin.<n>` — прошлые версии (`n` ≥ 1 без ведущих нулей),
#: `*.tmp` — новые версии до подмены (их снимает и общее правило `*.tmp`, но здесь — при любом `hash_include`).
PROTECTED_STORE_FILE = 'settings.bin'
PROTECTED_LOCK_FILE = 'settings.lock'
_TMP_SUFFIX = '.tmp'


def is_protected_store_file(name):
    """Имя файла защищённых настроек модуля (без папки)? Регистр — как есть: вызывающий приводит его сам."""
    if name in (PROTECTED_STORE_FILE, PROTECTED_LOCK_FILE):
        return True
    if name.endswith(_TMP_SUFFIX):
        name = name[:-len(_TMP_SUFFIX)]
        if name == PROTECTED_STORE_FILE:
            return True
    prefix = PROTECTED_STORE_FILE + '.'
    if not name.startswith(prefix):
        return False
    tail = name[len(prefix):]
    return tail.isdigit() and tail.isascii() and not tail.startswith('0')


@dataclasses.dataclass(frozen=True, slots=True)
class IntegrityReport:
    """Расхождения перечней: изменённые, пропавшие (в табеле, но нет в папке) и лишние (в папке под правилом, но нет
    в табеле) пути; `ok` — расхождений нет."""

    changed: tuple
    missing: tuple
    extra: tuple

    @property
    def ok(self):
        return not (self.changed or self.missing or self.extra)

    def describe(self):
        parts = []
        if self.changed:
            parts.append('изменены: ' + ', '.join(self.changed))
        if self.missing:
            parts.append('пропали: ' + ', '.join(self.missing))
        if self.extra:
            parts.append('лишние: ' + ', '.join(self.extra))
        return '; '.join(parts) if parts else 'расхождений нет'


def normalize(path):
    """Нормализованный путь перечня: разделитель `/`, без учёта регистра (порядок и сравнение — по нему)."""
    return path.replace('\\', '/').casefold()


_normalize = normalize


def _in_excluded_dir(parts):
    return any(part in ALWAYS_EXCLUDE_DIRS for part in parts[:-1])


def select(entries, include, exclude):
    """Выбрать из относительных путей `entries` те, что попадают под правило; вернуть кортеж в порядке
    нормализованного пути. `include`/`exclude` — шаблоны модуля (`hash_include`/`hash_exclude`)."""
    include = wildcards.check_patterns(include)
    exclude = wildcards.check_patterns(exclude)
    chosen = {}
    for entry in entries:
        key = _normalize(entry)
        parts = key.split('/')
        name = parts[-1]
        if _in_excluded_dir(parts) or key == SETTINGS_FILE or is_protected_store_file(name):
            continue
        if wildcards.matches_any(ALWAYS_EXCLUDE_FILES, name) and not wildcards.matches_any(include, key):
            continue
        if wildcards.matches_any(exclude, key):
            continue
        if wildcards.matches_any(DEFAULT_INCLUDE, name) or wildcards.matches_any(include, key):
            chosen[key] = entry.replace('\\', '/')
    return tuple(chosen[key] for key in sorted(chosen))


def rule_digest(include, exclude):
    """Хеш правила включения: канонизированная запись шаблонов модуля."""
    text = 'include=' + '|'.join(sorted(include)) + ';exclude=' + '|'.join(sorted(exclude))
    return hashlib.new(ALGORITHM, text.encode('utf-8')).hexdigest()


def compare(expected, actual):
    """Сверить перечень табеля `expected` с фактическим `actual` (оба — путь → хеш, включая `RULE_KEY`)."""
    expected_keys = {_normalize(key): key for key in expected}
    actual_keys = {_normalize(key): key for key in actual}
    changed, missing, extra = [], [], []
    for key in sorted(expected_keys):
        if key not in actual_keys:
            missing.append(expected_keys[key])
        elif expected[expected_keys[key]] != actual[actual_keys[key]]:
            changed.append(actual_keys[key])
    for key in sorted(actual_keys):
        if key not in expected_keys:
            extra.append(actual_keys[key])
    return IntegrityReport(tuple(changed), tuple(missing), tuple(extra))
