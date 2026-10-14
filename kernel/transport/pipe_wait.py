# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидание данных в трубе с таймаутом — один лист на две стороны (ТЗ 1.15ж, пакет 4.11: TRN-08; вердикт 3.3).

Зовут его канал байт процесса без ядра (`channel.py`, воркер пула) и тела встроенных актов `stdio.*`
(`kernel/acts/builtin/stdio/`) — до этого пакета обе стороны держали по копии платформенного кода. Лист не
импортирует ничего из системы: ни ядра, ни актов, ни слоя `sync/` — поэтому его можно звать там, где ядра нет,
и из тел актов, которым вне `kernel.acts` можно только его (поимённо, правило линтера `kernel_layer_direction`). Это строка белого
списка концепта 041 («Ключевые правила», п.1) — поимённо, в `tools/lint/rules_imports.py`.

POSIX — `select`; Windows — `PeekNamedPipe` через `ctypes` с опросом малым шагом (`select` на пайпах Windows не
работает). Чтение и запись здесь не живут: у стороны без ядра они над голым дескриптором, у тел актов — над
`io.FileIO` с собственной проверкой закрытия, и это разные функции.
"""
import sys
import time

#: Шаг опроса пайпа на Windows.
PEEK_STEP = 0.005

if sys.platform == 'win32':
    import ctypes
    import ctypes.wintypes
    import msvcrt

    def wait_readable(fd, timeout):
        """Есть ли данные в пайпе (или он сломан) в течение `timeout` секунд — `PeekNamedPipe`."""
        handle = msvcrt.get_osfhandle(fd)
        available = ctypes.wintypes.DWORD(0)
        deadline = time.monotonic() + timeout
        while True:
            ok = ctypes.windll.kernel32.PeekNamedPipe(ctypes.wintypes.HANDLE(handle), None, 0, None,
                                                      ctypes.byref(available), None)
            if not ok or available.value:
                return True                       # данные есть, либо пайп сломан — чтение отдаст конец потока
            if time.monotonic() >= deadline:
                return False
            time.sleep(PEEK_STEP)
else:
    import select

    def wait_readable(fd, timeout):
        """Есть ли данные в дескрипторе (или он закрыт собеседником) в течение `timeout` секунд — `select`."""
        ready, _, _ = select.select([fd], [], [], timeout)
        return bool(ready)
