# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Тупая программа» стенда: построчное эхо голым stdlib, о нашей системе не знает ничего (ТЗ 1.11б §4.9).
Строка с префиксом `print:` дополнительно печатает текст в stderr — чтобы стенд видел, что чужой stderr доступен."""
import sys

for line in sys.stdin.buffer:
    if line.startswith(b'print:'):
        sys.stderr.write('stderr: ' + line[6:].decode('utf-8', 'replace'))
        sys.stderr.flush()
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
sys.exit(0)
