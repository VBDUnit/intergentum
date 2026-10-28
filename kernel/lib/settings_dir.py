# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Папка настроек пользователя по ОС (ТЗ `TZ_kernel_settings_storage_and_timers` §0; решение архитектора 28.10).

Умолчания живут в поставке (репозиторий) и не пишутся; всё, что меняется, — в папке настроек пользователя, как у
большинства программ: Windows — `%APPDATA%`, macOS и iOS — `~/Library/Application Support`, Unix-семейство (Linux,
Android, BSD) — `$XDG_CONFIG_HOME` либо `~/.config`. ОС неизвестна или папку не определить — текущая папка процесса.
Чистая функция: платформу, окружение, домашнюю и текущую папки даёт вызывающий (точка входа до ядра); ни ОС, ни
файлов либа не трогает.
"""
import ntpath
import posixpath

__all__ = ('SETTINGS_DIR_NAME', 'settings_dir_for')

#: Имя папки настроек — так подписано окно интерфейса (решение архитектора 28.10, вопрос В3).
SETTINGS_DIR_NAME = 'Intergentum'
#: Начала `sys.platform` Unix-семейства с папкой `~/.config` (спецификация XDG Base Directory).
_XDG_PLATFORMS = ('linux', 'android', 'freebsd', 'openbsd', 'netbsd', 'dragonfly')
_APPLE_PLATFORMS = ('darwin', 'ios')


def settings_dir_for(platform, environ, home, cwd):
    """Папка настроек для `platform` (значение `sys.platform`), окружения `environ`, домашней папки `home` (`None` —
    не известна) и текущей папки `cwd`."""
    if platform == 'win32':
        appdata = environ.get('APPDATA')
        if appdata and ntpath.isabs(appdata):
            return ntpath.join(appdata, SETTINGS_DIR_NAME)
        return ntpath.join(cwd, SETTINGS_DIR_NAME)
    if platform in _APPLE_PLATFORMS:
        if home:
            return posixpath.join(home, 'Library', 'Application Support', SETTINGS_DIR_NAME)
        return posixpath.join(cwd, SETTINGS_DIR_NAME)
    if platform.startswith(_XDG_PLATFORMS):
        config = environ.get('XDG_CONFIG_HOME')
        if config and posixpath.isabs(config):      # XDG: относительный путь в переменной недействителен
            return posixpath.join(config, SETTINGS_DIR_NAME)
        if home:
            return posixpath.join(home, '.config', SETTINGS_DIR_NAME)
        return posixpath.join(cwd, SETTINGS_DIR_NAME)
    return _join(cwd, SETTINGS_DIR_NAME)


def _join(cwd, name):
    """Неизвестная ОС: разделитель — тот, что уже стоит в текущей папке."""
    return ntpath.join(cwd, name) if '\\' in cwd and '/' not in cwd else posixpath.join(cwd, name)
