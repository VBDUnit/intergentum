# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Очистка пути без обращений к миру — утилита ядра (арх 040 §6.3; записка `design_text_render.md` §8).

Чистая текстовая функция: ни одного обращения к диску, поэтому годится и для чтения настроек ядра до загрузки
модулей, и под замком ядра. Гарантия: результат безобиден — без нулевого байта, без `..`, без резервированных имён
Windows и запрещённых символов, в нормальной форме NFC; с якорем — лежит внутри якорного каталога, и это можно
проверить простым сравнением компонентов. Опасный путь не «исправляется», а отвергается диагностируемой ошибкой:
`../../etc` молча превратившийся в `etc` выглядел бы целым и вёл бы не туда.

Функция слепа к ссылкам и реальной ФС: зрячая канонизация (с развёрткой ссылок) — дело модуля файлов поверх актов.
Разделители `/` и `\\` равноправны (чужой путь мог прийти с любой ОС, а `..\\` — такой же выход наверх, как `../`);
на выходе — `/`.
"""
import unicodedata

#: Потолок длины пути в символах. Физика: PATH_MAX Linux — 4096 байт с завершающим нулём; длиннее путь не откроет
#: ни одна POSIX-система, а на Windows длинные пути — расширение, на которое не опираемся.
MAX_PATH_LENGTH = 4096
#: Потолок длины компонента. Физика: NAME_MAX — 255 на ext4, NTFS, APFS.
MAX_COMPONENT_LENGTH = 255
#: Имена устройств Windows: файл с таким именем (с любым расширением) открывает устройство, а не файл.
_RESERVED = frozenset(('con', 'prn', 'aux', 'nul', *(f'com{n}' for n in range(1, 10)),
                       *(f'lpt{n}' for n in range(1, 10))))
#: Символы, недопустимые в именах на Windows; двоеточие разрешено только в букве диска.
_FORBIDDEN = frozenset('<>:"|?*') | frozenset(chr(code) for code in range(1, 32))
_LETTERS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ')


class PathSanitizeError(ValueError):
    """Путь опасен или невалиден: отказ с причиной, путь не исправляется."""


def _drive_root(normalized):
    """Путь (с разделителями `/`) начинается с корня диска Windows: латинская буква, двоеточие и разделитель — либо
    голое `C:` целиком (вердикт к отчёту 1.15ж, вопрос 11: это может значить только диск C, его корень; «текущего
    каталога диска» в системе нет)."""
    if len(normalized) < 2 or normalized[1] != ':' or normalized[0] not in _LETTERS:
        return False
    return len(normalized) == 2 or normalized[2] == '/'


def _drive_with_name(normalized):
    """`C:папка` — буква, двоеточие и сразу имя: двусмысленно (в Windows — «папка в текущем каталоге диска»), отказ."""
    return len(normalized) > 2 and normalized[1] == ':' and normalized[0] in _LETTERS and normalized[2] != '/'


def is_absolute_path(path):
    """Абсолютный ли путь — одно определение на всё ядро (ТЗ 1.15ж, пакет 4.14: R-03; было четыре, расходились на
    `C:` и на не-латинской «букве»). Абсолютный — начинается с разделителя (корень POSIX, UNC `\\\\srv\\share`) или с корня
    диска (`C:/`, `c:\\`, голое `C:` — корень диска); `C:папка` — не абсолютный; цифра или не-латинская
    буква — не диск. Разделители `/` и `\\` равноправны. Чисто текстовая, к диску не ходит."""
    if not isinstance(path, str):
        raise TypeError(f'путь — строка, получено {type(path).__name__}')
    normalized = path.replace('\\', '/')
    return normalized.startswith('/') or _drive_root(normalized)


def _split(path, what):
    """`(корень, компоненты)`: корень — `'/'`, `'C:/'` или `''` (относительный путь)."""
    if not isinstance(path, str):
        raise TypeError(f'{what} — строка, получено {type(path).__name__}')
    if '\x00' in path:
        raise PathSanitizeError(f'{what} {path!r}: нулевой байт в пути')
    path = unicodedata.normalize('NFC', path).replace('\\', '/')
    root = ''
    if _drive_with_name(path):
        raise PathSanitizeError(f'{what} {path!r}: диск без разделителя перед именем двусмыслен — имелось в виду '
                                f'{path[0].upper()}:/{path[2:]}?')
    if _drive_root(path):                        # голое `C:` — корень диска
        root, path = path[0].upper() + ':/', path[2:]
    elif path.startswith('/'):
        root = '/'
    parts = []
    for part in path.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if not parts:
                raise PathSanitizeError(f'{what} {path!r}: «..» выходит за начало пути')
            parts.pop()
            continue
        _check_component(part, path, what)
        parts.append(part)
    return root, parts


def _check_component(part, path, what):
    if len(part) > MAX_COMPONENT_LENGTH:
        raise PathSanitizeError(f'{what} {path!r}: компонент длиннее {MAX_COMPONENT_LENGTH} символов')
    bad = sorted(set(part) & _FORBIDDEN)
    if bad:
        raise PathSanitizeError(f'{what} {path!r}: недопустимые символы {bad!r} в компоненте {part!r}')
    if part[-1] in '. ':
        raise PathSanitizeError(f'{what} {path!r}: компонент {part!r} оканчивается точкой или пробелом')
    if part.split('.', 1)[0].lower() in _RESERVED:
        raise PathSanitizeError(f'{what} {path!r}: {part!r} — резервированное имя устройства Windows')


def _join(root, parts):
    return root + '/'.join(parts) if root else '/'.join(parts)


def sanitize_path(path, anchor=None):
    """Очищенный путь (строка) или `PathSanitizeError`; с якорем — относительный путь отсчитывается от якоря,
    а результат обязан лежать внутри якорного каталога."""
    if anchor is None:
        root, parts = _split(path, 'путь')
    else:
        anchor_root, anchor_parts = _split(anchor, 'якорь')
        if not anchor_root:
            raise PathSanitizeError(f'якорь {anchor!r} должен быть абсолютным путём')
        if not isinstance(path, str):
            raise TypeError(f'путь — строка, получено {type(path).__name__}')
        if is_absolute_path(path):
            root, parts = _split(path, 'путь')
        else:                                    # относительный — от якоря: «..» проверяется уже от его корня
            root, parts = _split(_join(anchor_root, anchor_parts) + '/' + path, 'путь')
        if root != anchor_root or parts[:len(anchor_parts)] != anchor_parts:
            raise PathSanitizeError(f'путь {path!r} выходит за якорный каталог {_join(anchor_root, anchor_parts)!r}')
    if not root and not parts:
        raise PathSanitizeError(f'путь {path!r}: пустой путь')
    result = _join(root, parts)
    if len(result) > MAX_PATH_LENGTH:
        raise PathSanitizeError(f'путь длиной {len(result)} символов длиннее {MAX_PATH_LENGTH}')
    return result
