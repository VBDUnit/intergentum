---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: system-info-displays-and-vram
description: Interpret active display modes, model names and GPU memory. Use this skill for physical versus logical screen counts, refresh rates in hertz, discrete graphics adapters and unified memory on integrated devices.
---

The active display mode describes the resolution and refresh rate presented to the OS. Logical surfaces can cover several screens. A screen can lack a reported product name or refresh rate. Dedicated VRAM is separate from system RAM. An integrated GPU may use a unified pool. State whether the measurement is dedicated memory, a shared pool, or unavailable. Report screen properties and GPU properties separately.
