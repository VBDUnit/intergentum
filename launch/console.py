# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Консоль Windows в UTF-8 на время работы процесса (арх 070 §2 шаг 1, канон v26.127) — до-ядерный код хозяина.

Байты канала — всегда UTF-8 (`075`), а консоль Windows по умолчанию показывает их в кодовой странице ОС (866 у русской
Windows): человек видит кракозябры. Если stdin или stdout процесса — консоль, её страницы ввода и вывода переключаются
на UTF-8; прежние возвращает функция, которую точка входа зовёт при выходе: консоль принадлежит не системе. Пайп
(дочерний процесс, внешний MCP-клиент, перенаправление в файл) не консоль — переключения нет. Отказ ОС не роняет
запуск: строка в stderr, работа дальше. Ядро о консоли не знает.
"""
import sys

#: Кодовая страница UTF-8 консоли Windows.
UTF8_CODE_PAGE = 65001


class WindowsConsoleApi:
    """Платформенные вызовы консоли Windows. Страницы общие для всех дескрипторов одной консоли."""

    def __init__(self):
        import ctypes
        import msvcrt
        from ctypes import wintypes
        self._ctypes = ctypes
        self._msvcrt = msvcrt
        self._dword = wintypes.DWORD
        self._kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    def is_console(self, fd):
        try:
            handle = self._msvcrt.get_osfhandle(fd)
        except OSError:
            return False                # дескриптор закрыт — не консоль
        mode = self._dword()
        return bool(self._kernel32.GetConsoleMode(handle, self._ctypes.byref(mode)))

    def get_input_code_page(self):
        return self._kernel32.GetConsoleCP()

    def get_output_code_page(self):
        return self._kernel32.GetConsoleOutputCP()

    def set_input_code_page(self, page):
        return bool(self._kernel32.SetConsoleCP(page))

    def set_output_code_page(self, page):
        return bool(self._kernel32.SetConsoleOutputCP(page))


def platform_console_api():
    """API консоли этой ОС; вне Windows — `None` (переключать нечего)."""
    return WindowsConsoleApi() if sys.platform == 'win32' else None


def switch_console_to_utf8(fds, api, stderr):
    """Переключить консоль на UTF-8, если хоть один из `fds` (stdin, сохранённый stdout) — консоль.
    → функция возврата прежних страниц; повторный вызов ничего не делает."""
    if api is None or not any(api.is_console(fd) for fd in fds):
        return _nothing
    pages = (('input', api.get_input_code_page, api.set_input_code_page),
             ('output', api.get_output_code_page, api.set_output_code_page))
    changed = []
    for side, get_page, set_page in pages:
        previous = get_page()
        if previous == UTF8_CODE_PAGE:
            continue
        if set_page(UTF8_CODE_PAGE):
            changed.append((set_page, previous))
        else:
            stderr.write(f'launch: консоль не переключилась на UTF-8 ({UTF8_CODE_PAGE}), сторона {side}: '
                         f'текст в консоли может выглядеть кракозябрами\n')

    def restore():
        while changed:
            set_page, previous = changed.pop()
            set_page(previous)
    return restore


def _nothing():
    pass
