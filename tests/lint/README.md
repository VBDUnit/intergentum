<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# tests/lint — contract-тесты линтеров

На каждое правило линтера — папка `tests/lint/<id>/` с `bad.py` (линтер обязан сработать ровно на указанных строках) и `good.py` (обязан молчать); правило без пары не принимается (навык `linters` §4, §7). Грязный стенд со всеми нарушениями сразу — `tests/lint/dirty_module/`.

Запуск: всегда (`python -m tests`). Правил пока нет — линтеры пишутся следующим заходом фазы 0.
