# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отпечаток окружения (арх II.5.3–II.5.5): состав установленных библиотек парами «имя, версия» и две свёртки.

Свёртка состава — по именам (появилась или исчезла библиотека), свёртка версий — по парам (сменилась версия при том
же составе: почти всегда чужая установка сдвинула зависимость). Хранится и сам список — чтобы сказать оператору,
**что именно** изменилось. Пары снимает процесс скрипта перед прогоном стандартными средствами языка (рамка
`hello`); здесь — свёртка, сравнение с прошлым отпечатком и оповещение INFO `env_changed` с разбором.

Отпечаток — для скриптов агента и только для них (арх II.5.4): библиотеки контента за нашими пакетами внешних
зависимостей не имеют, сдвинуть их установкой нельзя. Свёртка — sha256 полей через нулевой символ: вход хеш-функции,
а не обмен данными (как паспорт машины ядра)."""
import dataclasses
import hashlib

from kernel.notifications import SEVERITY_INFO
from modules.python_scripts import state

#: Сколько имён каждого рода класть в оповещение: разбор для человека, а не полный перечень.
REPORT_NAMES = 64
#: Длина свёртки в мете ответа, шестнадцатеричных знаков: различить окружения хватает, ленту не раздувает.
DIGEST_CHARS = 16


def _digest(fields):
    return hashlib.sha256('\x00'.join(fields).encode('utf-8')).hexdigest()[:DIGEST_CHARS]


@dataclasses.dataclass(frozen=True)
class Fingerprint:
    python: str
    packages: tuple         # пары (имя, версия), по имени
    names_hash: str
    versions_hash: str


def build(hello):
    """Отпечаток из рамки `hello` процесса скрипта."""
    packages = tuple(sorted((str(name), str(version)) for name, version in hello.get('packages') or ()))
    return Fingerprint(python=str(hello.get('python', '')), packages=packages,
                       names_hash=_digest([name for name, _version in packages]),
                       versions_hash=_digest([f'{name}=={version}' for name, version in packages]))


def remember(current):
    """Сравнить с прошлым отпечатком и запомнить новый; расхождение — INFO `env_changed` с разбором (арх §14а)."""
    previous, state.FINGERPRINT = state.FINGERPRINT, current
    if previous is None or (previous.versions_hash == current.versions_hash and previous.python == current.python):
        return
    before, after = dict(previous.packages), dict(current.packages)
    appeared = sorted(set(after) - set(before))
    vanished = sorted(set(before) - set(after))
    changed = sorted(name for name in set(before) & set(after) if before[name] != after[name])
    state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'python_scripts.env_changed', {
        'python': [previous.python, current.python],
        'composition_changed': previous.names_hash != current.names_hash,
        'appeared': [f'{name}=={after[name]}' for name in appeared[:REPORT_NAMES]],
        'vanished': [f'{name}=={before[name]}' for name in vanished[:REPORT_NAMES]],
        'changed': [f'{name}: {before[name]} → {after[name]}' for name in changed[:REPORT_NAMES]]})
