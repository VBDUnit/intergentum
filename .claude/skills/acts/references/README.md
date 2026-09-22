<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# references/ навыка `acts`

Эталонные образцы (пишутся слоем 2б после вердикта по тексту SKILL.md):
- `act_bare_async_fs_read.py` — голый асинхронный акт диска.
- `act_atomic_sys_time.py` — атомарный акт.
- `act_wrapped_fs_read_virtualized.py` — обёрнутый акт с маршрутизацией в обёртке.
- `act_iterator_net_stream.py` — тройка begin/next/finish с карантином.
- `contract_tests_act.py` — contract-тесты §14 как шаблон.
