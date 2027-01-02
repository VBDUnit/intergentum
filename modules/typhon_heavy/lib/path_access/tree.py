# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Containment and effective rule tables for literal path declarations."""
from itertools import chain
from typing import NamedTuple

from . import Entry, MODES, parse

_OPERATIONS = {'ro': 1, 'wo': 2, 'rw': 3, 'deny': 0, 'hide_and_deny': 0}
_FORM = {
    'base': ('для относительного пути нужна рабочая папка', 'a relative path requires a working folder'),
    'invalid': ('недопустимая форма пути', 'invalid path form'),
    'unc': ('сетевой путь UNC не поддерживается на этой границе',
            'a UNC path is not supported at this boundary'),
    'pattern': ('путь для проверки границы доступа должен быть буквальным, без *, ? и [',
                'an access boundary must be a literal path without *, ? or ['),
    'outer_space': ('пробельный символ на конце пути неоднозначен; объяви родительскую папку',
                    'trailing whitespace in a path is ambiguous; declare the containing folder'),
}


def _position(entry, language):
    if language == 'en':
        return f'line {entry.line}, column {entry.column}'
    return f'строка {entry.line}, столбец {entry.column}'


class DeclarationError(ValueError):
    def __init__(self, entry, reason, previous=None):
        self.entry = entry
        self.reason = reason
        self.previous = previous
        super().__init__(self.message('en'))

    def message(self, language):
        position = _position(self.entry, language)
        if self.previous is not None:
            earlier = _position(self.previous, language)
            if language == 'en':
                return (f'paths, {position}: path {self.entry.path} has conflicting access modes '
                        f'{self.previous.mode} ({earlier}) and {self.entry.mode} ({position}). Specify one mode')
            return (f'paths, {position}: для пути {self.entry.path} указаны разные режимы доступа '
                    f'{self.previous.mode} ({earlier}) и {self.entry.mode} ({position}). Оставь один режим')
        ru, en = _FORM[self.reason]
        return f'paths, {position}: {en if language == "en" else ru}'


class Declaration(NamedTuple):
    path: str
    mode: str
    source: Entry | None


def spell_absolute(entry, base, is_absolute, sanitize, *, normalize_unc=None):
    """Use the system's separator and drive conventions before platform-specific validation."""
    path = entry.path.replace('\\', '/')
    if not is_absolute(path):
        if base is None:
            raise DeclarationError(entry, 'base')
        path = base if path == '.' else base.replace('\\', '/').rstrip('/') + '/' + path
    if path.startswith('//') and not path.startswith('///'):
        if normalize_unc is None:
            raise DeclarationError(entry, 'unc')
        clean = normalize_unc(path)
        if clean is None:
            raise DeclarationError(entry, 'invalid')
        return clean
    try:
        return sanitize(path)
    except ValueError:
        raise DeclarationError(entry, 'invalid') from None


def _pattern(path):
    return any(char in path for char in '*?[')


def path_key(path, fold):
    """Keep POSIX, drive and UNC roots distinct. Compare complete components."""
    text = path.lower() if fold else path
    if text.startswith('//'):
        server, share, *tail = text[2:].rstrip('/').split('/')
        return ('//' + server + '/' + share, *tail)
    root, _, tail = text.partition('/')
    return (root + '/', *filter(None, tail.split('/')))


def declarations(text, normalize, *, fold, policy=False, literal=False, corrections=None):
    """Normalize every entry, keep its source, and reject conflicting modes before any reduction."""
    by_path = {}
    for entry in parse(text, policy=policy, corrections=corrections):
        if literal and _pattern(entry.path):
            raise DeclarationError(entry, 'pattern')
        path = normalize(entry)
        if path != path.strip():              # both RuleSet constructors trim the whole path
            raise DeclarationError(entry, 'outer_space')
        if literal and _pattern(path):
            raise DeclarationError(entry, 'pattern')
        mode = MODES.get(entry.mode, entry.mode)
        key = path_key(path, fold)
        earlier = by_path.setdefault(key, Declaration(path, mode, entry))
        if earlier.mode != mode:
            raise DeclarationError(entry, 'conflict', earlier.source)
    return by_path


def _resolve(table, key):
    while key:
        rule = table.get(key)
        if rule is not None:
            return rule
        key = key[:-1]
    return None


def excess(request, allowed):
    """Check both tables' boundaries. Each region between them inherits one mode from each table."""
    for key in chain(request, (key for key in allowed if key not in request)):
        requested = _resolve(request, key)
        if requested is None:
            continue
        limit = _resolve(allowed, key)
        permitted = _OPERATIONS[limit.mode] if limit is not None else 0
        missing = _OPERATIONS[requested.mode] & ~permitted
        if missing:
            return requested.source, missing, key in request
    return None


def outside_projection(declared, root, *, fold):
    """Files supplies the projection's access rules for this activity."""
    prefix = path_key(root, fold)
    return {key: entry for key, entry in declared.items() if key[:len(prefix)] != prefix}


def effective_rules(declared, service, *, fold):
    """Remove redundant literal declarations before handing rules to the strict consumer."""
    rules = [(item.path, item.mode) for item in declared.values()]
    if any(_pattern(path) for path, _ in chain(service, rules)):
        return [*service, *rules]
    bases = {path_key(path, fold): Declaration(path, mode, None) for path, mode in service}
    if len(bases) != len(service) or bases.keys() & declared.keys():
        return [*service, *rules]
    # An equivalent descendant leaves the shortest root used by the link checks intact.
    table = {**bases, **declared}
    result = []
    for key, entry in table.items():
        parent = _resolve(table, key[:-1])
        if parent is None or parent.mode != entry.mode:
            result.append((entry.path, entry.mode))
    return result
