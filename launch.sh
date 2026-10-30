#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# Простой запуск системы на Linux и macOS (`launch.command` зовёт этот файл). Дополнительный способ: прежние
# (`python3 -m launch.main` из корня репозитория, с флагами) работают как были. Python пишет в UTF-8 при любой локали
# (PYTHONUTF8); строки этого скрипта — на языке терминала, при локали без UTF-8 кириллица может не прочитаться —
# поэтому каждое сообщение продублировано по-английски. Ищет Python 3.11 или новее: python3, затем python3.13,
# python3.12, python3.11 (дистрибутив мог оставить старый python3 рядом с новым), затем python. Система упала, а
# терминал открыт двойным щелчком — ждёт Enter, чтобы ошибку было видно; Ctrl+C (код 130) — без ожидания.
cd "$(dirname "$0")" || exit 1
PYTHONUTF8=1
PYTHONIOENCODING=utf-8
export PYTHONUTF8 PYTHONIOENCODING
PY=
for candidate in python3 python3.13 python3.12 python3.11 python; do
    if command -v "$candidate" >/dev/null 2>&1 \
            && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        PY=$candidate
        break
    fi
done

wait_key() {
    if [ -t 0 ]; then
        printf '%s\n' 'Нажмите Enter, чтобы закрыть. / Press Enter to close.'
        read -r _
    fi
}

if [ -z "$PY" ]; then
    printf '%s\n' 'Не найден Python 3.11 или новее. Установите его с https://www.python.org/downloads/' \
        '(Linux — также пакетом дистрибутива, например python3.12).' '' \
        'Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/' \
        '(on Linux — also from your distribution, e.g. the python3.12 package).'
    wait_key
    exit 1
fi
"$PY" -m launch.main "$@"
code=$?
if [ "$code" -ne 0 ] && [ "$code" -ne 130 ]; then
    printf '\n%s\n%s\n' "Система завершилась с кодом $code — текст ошибки выше." \
        "The system exited with code $code — the error is above."
    wait_key
fi
exit "$code"
