# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Консоль Windows в UTF-8 на время работы процесса (арх 070 §2 шаг 1, канон v26.127): точка входа переключает
кодовые страницы консоли, если stdin или stdout — консоль, и возвращает прежние при выходе. Платформенные вызовы —
поддельным API: Windows-тестов в репозитории нет."""
import io
import unittest

from launch.console import UTF8_CODE_PAGE, switch_console_to_utf8


class FakeConsoleApi:
    """Консоль одна на процесс: кодовые страницы общие для всех её дескрипторов."""

    def __init__(self, console_fds=(), input_page=866, output_page=866, refuse_set=False):
        self.console_fds = set(console_fds)
        self.input_page = input_page
        self.output_page = output_page
        self.refuse_set = refuse_set
        self.calls = []

    def is_console(self, fd):
        return fd in self.console_fds

    def get_input_code_page(self):
        return self.input_page

    def get_output_code_page(self):
        return self.output_page

    def set_input_code_page(self, page):
        self.calls.append(('input', page))
        if self.refuse_set:
            return False
        self.input_page = page
        return True

    def set_output_code_page(self, page):
        self.calls.append(('output', page))
        if self.refuse_set:
            return False
        self.output_page = page
        return True


class ConsoleUtf8Test(unittest.TestCase):
    def test_console_stdout_switches_both_pages_and_restores_them(self):
        api = FakeConsoleApi(console_fds={7}, input_page=866, output_page=1251)
        restore = switch_console_to_utf8((0, 7), api, io.StringIO())
        self.assertEqual((api.input_page, api.output_page), (UTF8_CODE_PAGE, UTF8_CODE_PAGE))
        restore()
        self.assertEqual((api.input_page, api.output_page), (866, 1251))

    def test_console_stdin_alone_is_enough(self):
        api = FakeConsoleApi(console_fds={0})
        switch_console_to_utf8((0, 7), api, io.StringIO())
        self.assertEqual(api.output_page, UTF8_CODE_PAGE)

    def test_pipe_is_not_touched(self):
        api = FakeConsoleApi(console_fds=())
        restore = switch_console_to_utf8((0, 7), api, io.StringIO())
        restore()
        self.assertEqual(api.calls, [])

    def test_already_utf8_console_is_not_touched(self):
        api = FakeConsoleApi(console_fds={7}, input_page=UTF8_CODE_PAGE, output_page=UTF8_CODE_PAGE)
        restore = switch_console_to_utf8((0, 7), api, io.StringIO())
        restore()
        self.assertEqual(api.calls, [])

    def test_restore_is_idempotent(self):
        api = FakeConsoleApi(console_fds={7})
        restore = switch_console_to_utf8((0, 7), api, io.StringIO())
        restore()
        api.calls.clear()
        restore()
        self.assertEqual(api.calls, [])

    def test_refusal_does_not_break_launch_and_is_reported(self):
        api = FakeConsoleApi(console_fds={7}, refuse_set=True)
        stderr = io.StringIO()
        restore = switch_console_to_utf8((0, 7), api, stderr)
        restore()
        self.assertIn('65001', stderr.getvalue())
        self.assertEqual((api.input_page, api.output_page), (866, 866))

    def test_without_platform_api_nothing_happens(self):
        restore = switch_console_to_utf8((0, 7), None, io.StringIO())
        restore()


if __name__ == '__main__':
    unittest.main()
