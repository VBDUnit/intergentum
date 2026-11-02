# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери хоста библиотек в процессе системы (контракты — `lib/microaudio/host.py`, `lib/microvideo/host.py`).

В процессе системы либы мира не касаются вовсе: здесь только распознавание по шапке и чтение меты, а декод, кадры и
звук идут в воркерах пула (арх §9). Двери ставятся, чтобы ни одна либа не взяла дверь по умолчанию на stdlib (голые
файлы и процессы в процессе системы — нарушение):

- microaudio — дверь без методов: путей и асинхронного процесса либа не получит (`UnsupportedError`), байты и объект
  источника работают;
- microvideo — все методы обязательны: каждый отказывает `OSError` «в процессе системы мира нет», ядра Rust нет,
  звука нет, процесс один.

Дверь стороны воркера (окна из чанка, процессы декода) — в `effectors/external_environment/`."""


class AudioSystemHost:
    """Дверь microaudio в процессе системы: необязательных методов нет — мира нет."""


class VideoSystemHost:
    """Дверь microvideo в процессе системы: мира нет."""

    @staticmethod
    def _refuse(what):
        raise OSError(f'microvideo has no {what} in the system process: video work runs in pool workers')

    def file_open(self, path):
        self._refuse('files')

    def native_core(self, name, abi_version, functions):
        return None

    def audio_library(self):
        return None

    def cpu_count(self):
        return 1

    def shm_create(self, size):
        self._refuse('shared memory')

    def shm_attach(self, name):
        self._refuse('shared memory')

    def shared_ints(self, n):
        self._refuse('shared memory')

    def condition(self):
        self._refuse('process synchronization')

    def pipe(self):
        self._refuse('pipes')

    def process_start(self, target, args):
        self._refuse('processes')

    def parallel_map(self, target, tasks, workers):
        self._refuse('processes')

    async def stdio_process_start(self, target, args):
        self._refuse('processes')

    def stdio_channel(self):
        self._refuse('a parent channel')
