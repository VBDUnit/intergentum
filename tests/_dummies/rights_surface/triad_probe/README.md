<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Болванка `triad_probe` — тестовые роли утилиты поверхности прав и триады

ТЗ: `docs_ru/dev/TZ/inbox_roles_06_11/tz_rights_surface_triad_06_11.md` (§6, §7). Роли написала сессия ролей и навыков;
оболочку модуля-болванки (`main.py`, `settings.toml`) и стенд, который её грузит, делает головная сессия. Навык `files`
— настоящий (модуль файлов); данные признаков — `tools/lint/data/triad_tools.toml`.

| роль | ожидание утилиты |
|---|---|
| `triad_probe.web_and_files` | **ошибка — триада в роли**: `web_search` (недоверенное, наружу) + навык `files` (конфиденциальное) |
| `triad_probe.shell` | **ошибка — триада в роли** одним тулом: `run_shell_command_full` |
| `triad_probe.leaky_parent` | **ошибка — поток вложений**: конфиденциальное (навык `files`) → `triad_probe.web_child` (наружу); `attachments` у `create_agent` без `uses: [role]` |
| `triad_probe.task_leak` | **предупреждение** — текст задачи к `triad_probe.web_child`; вложений нет — ошибки нет |
| `triad_probe.web_child` | чисто: недоверенное + наружу, без конфиденциального |
| `triad_probe.self_spawner` | **сноска — цикл** в графе детей |
| `triad_probe.ghost_skill` | **сноска** — `load_skill` называет навык `no-such-skill`, которого нет в каталоге |
| `triad_probe.research_like` | чисто: проба `notes.txt` не проходит `path.inside` `research/` → не конфиденциальное |

Положительные ответы на стоковой раскладке (`concierge`, `worker`, `reviewer`, роли исследования, `skill_author`) — ТЗ §7.
