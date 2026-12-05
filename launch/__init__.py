# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точки входа процессов — до-ядерный код (канон 070 §2: «точка входа процесса — функция `main` пакета»).

Здесь живёт то, что владеет циклом событий процесса: ядро циклом не владеет никогда (070, режим встраивания).
Первая точка входа — процесс-воркер пула (заход 1.11в); здесь же ляжет точка входа самой системы. Место утверждено
вердиктом архитектора при сдаче 1.11в; `launch/` — область линтера: запреты кода системы действуют, кроме правила
«внешний мир только актами» (до-ядерный код, актов ещё нет).
"""


def installed_main():
    """Expose the private installation root to the project's absolute imports for this process."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from launch.main import main
    return main()
