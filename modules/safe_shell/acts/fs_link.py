# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт модуля `fs.file.link_info` — сведения об имени БЕЗ разыменования ссылок: вид и число имён файла.

Либа оболочки запрещает агенту ходить по символическим ссылкам и в файлы с несколькими именами (жёсткие ссылки):
`/своя/мостик -> /чужая` обошёл бы перечень разрешённых путей. Для проверки ей нужен `lstat`, а среди актов ядра его
нет — `fs.file.info` разыменовывает ссылку, и ссылка выглядит обычным файлом. Поэтому акт свой (акты — у модулей,
решение архитектора 20.10).

Голый синхронный: один системный вызов к файловой системе. Нет имени — `None`, не ошибка: обычный случай для
проверки «есть ли»."""
import os
import stat

from kernel.acts.errors import ActRefusedValueError
from kernel.acts.model import KIND_BARE, PUBLIC, SYNC, ActArgument

LINK_INFO_ACT = 'fs.file.link_info'
CATEGORIES = ('filesystem', 'local')


def file_link_info(path):
    """`(вид, число имён)` для `path` без разыменования; вид — `file` / `directory` / `link` / `other`; нет — `None`."""
    if not isinstance(path, str) or not path:
        raise ActRefusedValueError(f'{LINK_INFO_ACT}: путь — непустая строка, получено {path!r}')
    try:
        details = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(details.st_mode):
        kind = 'link'
    elif stat.S_ISDIR(details.st_mode):
        kind = 'directory'
    elif stat.S_ISREG(details.st_mode):
        kind = 'file'
    else:
        kind = 'other'          # устройства, сокеты, каналы — «ненастоящие файлы»
    return kind, details.st_nlink


#: Паспорта актов: (имя, тело, категории, аргументы, описание) — регистрирует `main.init`.
ACTS = (
    (LINK_INFO_ACT, file_link_info, CATEGORIES, (ActArgument('path', kind='str', description='путь'),),
     'вид имени (файл, папка, ссылка, иное) и число его имён — без разыменования ссылок; нет имени — None'),
)
KIND = KIND_BARE
SYNCHRONY = SYNC
VISIBILITY = PUBLIC
