# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ответы мира лентовых точек и гейтов — исключениями ОС со стандартными текстами ОС (принцип «виртуальной
реальности»: вложения ленты отвечают как настоящая файловая система, ни служебных слов, ни внутренних имён).

Класс — наследник `OSError` по номеру ошибки (ответ мира — штатный исход акта, не поломка, навык `acts` §8 п.8);
текст — по номеру из своей таблицы (`os.strerror` читает локаль — внешний мир; таблица — то, что печатает glibc)."""
import errno

#: Стандартные тексты ОС по номеру ошибки (английские, как у POSIX `strerror`).
STANDARD_TEXTS = {
    errno.ENOENT: 'No such file or directory',
    errno.EEXIST: 'File exists',
    errno.EISDIR: 'Is a directory',
    errno.ENOTDIR: 'Not a directory',
    errno.EACCES: 'Permission denied',
    errno.EPERM: 'Operation not permitted',
    errno.EROFS: 'Read-only file system',
    errno.EXDEV: 'Invalid cross-device link',
    errno.EBUSY: 'Device or resource busy',
    errno.EOPNOTSUPP: 'Operation not supported',
    errno.EAGAIN: 'Resource temporarily unavailable',
    errno.EINVAL: 'Invalid argument',
    errno.EFBIG: 'File too large',
    errno.ENOTEMPTY: 'Directory not empty',
    errno.EBADF: 'Bad file descriptor',
}


def error(number, path=None, other=None):
    """`OSError` нужного класса (по номеру) со стандартным текстом; `other` — второй путь (переименование)."""
    text = STANDARD_TEXTS[number]
    if other is not None:
        return OSError(number, text, path, None, other)
    return OSError(number, text, path) if path is not None else OSError(number, text)


def not_found(path):
    return error(errno.ENOENT, path)


def exists(path):
    return error(errno.EEXIST, path)


def is_dir(path):
    return error(errno.EISDIR, path)


def not_dir(path):
    return error(errno.ENOTDIR, path)


def denied(path):
    return error(errno.EACCES, path)


def not_permitted(path):
    return error(errno.EPERM, path)


def read_only(path):
    return error(errno.EROFS, path)


def cross_device(source, target):
    return error(errno.EXDEV, source, target)


def busy(path):
    return error(errno.EBUSY, path)


def not_supported(path):
    return error(errno.EOPNOTSUPP, path)


def again(path):
    return error(errno.EAGAIN, path)


def invalid(path):
    return error(errno.EINVAL, path)


def too_large(path):
    return error(errno.EFBIG, path)


def bad_descriptor():
    return error(errno.EBADF)
