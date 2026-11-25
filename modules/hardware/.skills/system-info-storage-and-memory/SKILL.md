---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: system-info-storage-and-memory
description: Interpret system volume space, storage capacity, disk models and RAM. Use this skill for questions about NVMe or SATA storage, the distinction between physical devices and volumes, and conversions between bytes and binary units.
---

NVMe and SATA describe interfaces and command sets. A volume is a filesystem view over storage. Its capacity and writable free space can differ from the physical device capacity. Several identical drives may appear as separate entries. RAM capacity is measured in bytes. Convert to GiB by dividing by 1024 cubed and state the unit. Available RAM is an OS estimate and its definition can vary.
