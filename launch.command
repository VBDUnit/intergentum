#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# Простой запуск системы на macOS двойным щелчком в Finder (файл `.command` Finder открывает в Терминале, текущая
# папка — домашняя): всё делает `launch.sh` рядом.
exec "$(dirname "$0")/launch.sh" "$@"
