# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура процесса, который зависает после готовности и первого запроса."""
import sys
import time

from modules.hardware.protocol import READY, native_protocol


def main():
    frame, _holds = native_protocol().encode_object(READY)
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()
    sys.stdin.buffer.read1(65536)
    time.sleep(120)


if __name__ == '__main__':
    main()
