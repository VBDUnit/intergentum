# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручная проверка приветствия. Оснастка — не образец. Обычный прогон тестов её не запускает.

Из корня проекта: python -B -m tests.stand.gui.probe_input --local
"""
import argparse
import logging
import unittest

from tests.stand.gui._support import GuiStandCase, MODULE, as_module

ACT = 'gui.input.probe'


async def probe(kernel):
    """Тот же зарегистрированный акт, что и на автоматическом стенде. У окна нет команды его вызова."""
    with as_module(MODULE):
        act = kernel.acts.kernel_get_act_atomic(ACT)
        return (await act.run_async()).value


def main():
    parser = argparse.ArgumentParser(description='Одна локальная проверка версии без входа и подписки на ввод.')
    parser.add_argument('--local', action='store_true', required=True,
                        help='запросить приветствие на 127.0.0.1:41001 и закрыть соединение')
    parser.parse_args()

    class LocalProbe(GuiStandCase):
        async def runTest(self):
            self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
            self.answer = await probe(self.kernel)
            self.assert_no_warnings(self.kernel)

    logging.getLogger('asyncio').setLevel(logging.ERROR)
    check = LocalProbe()
    result = unittest.TestResult()
    check.run(result)
    if not result.wasSuccessful() or result.skipped:
        print('stand_error')
        return 2
    answer = check.answer
    if answer['status'] != 'greeting':
        print(answer['status'])
        return 1
    print('greeting  version=' + answer['version'] + '  protocol_version=' + answer['protocol_version'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
