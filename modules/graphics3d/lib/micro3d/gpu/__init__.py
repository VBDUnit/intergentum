# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""gpu — слой «GPU ОС» (`АРХ_GPU_ОС.md`, `ТЗ_GPU_ОС.md`): всё общение с графическим API ОС —
Direct3D 11 (Windows), OpenGL 4.3 core (Linux), Metal (macOS); растр и вычислительные шейдеры.
Потребители (рендереры) говорят только с контрактом `gpu.device` и не знают, какой API под ним.
Бэкенды — файлы внешней среды, грузятся лениво при первом `gpu_open` (не при `import micro3d`)."""
