<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# tests/soak — фоновое стоит ноль

Система под пустой нагрузкой часами: память не растёт, GC не копит, сторожа молчат, оповещений нет (§13.4).

Запуск: медленный слой — только `python -m tests --slow` или `FMAOS_TESTS_SLOW=1`.
