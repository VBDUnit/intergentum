---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: system-info-hardware-basics
description: Interpret CPU, OS and board properties for desktops, servers, ARM devices, and guests. Explain what a collector in a VM or container can observe and how to report physical cores, logical processors and frequency.
---

Physical cores are execution cores. Logical processors are scheduling contexts visible to the OS. A guest may see allocated virtual CPUs. Nominal, base and reported maximum frequency refer to different specifications. Give the label with the value. On ARM boards a CPU implementer and a board vendor can differ. A container and a VM can both be present. Their absence can be uncertain if runtime evidence is hidden.
