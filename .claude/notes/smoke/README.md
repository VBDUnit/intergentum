<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Смоук-сценарии сессии ролей и навыков

Папки сценариев (`scenario.toml` + `script.ty` [+ `workdir/`]) для тула `run_smoke_scenario`. Пока нет запускателя из
командной строки (письмо головной 05.11 §3.4), гоняются обвязкой стенда: `run_layout.py` (worker_files),
`run_more.py` (reviewer_files_read, concierge_graph) — `python .claude/notes/smoke/run_more.py More.test_graph`.
Трасса прогона: `read_trace.py <папка записи>`, `read_frame.py <папка записи> <часть id> <кадр, -1 — последний>`.

| сценарий | что проверяет | итог 06.11 |
|---|---|---|
| worker_files | консьерж → worker → навык `files` → запись `hello.txt` → ответ | passed |
| reviewer_files_read | консьерж → reviewer → навык `files-read` → чтение; запись запрещена | passed 06.11 после правила «предки — только запреты» (до него `load_skill("files-read")` резался списком консьержа); запись `forbidden.txt` — отказ «нет права» |
| concierge_graph | навык графов → `run_in_background` + `static_graph` → ответ графа приходит сам, консьерж свободен | passed |

Грабли скриптов: маркер успеха не должен встречаться в тексте вызова (человек закроет разговор раньше); проверка
«я уже звал X» — по уникальным аргументам (`write_file(path="hello.txt"`), не по имени тула (оно есть в примерах
методички); строка вызова в стиле Python — без переводов строк внутри строк; многострочный вызов — YAML.

Заметка для головной: отказ «Tool X did not start: there is no right for it. What you can use — list_tools()» советует
`list_tools`, даже если права на него у агента нет (у `reviewer` нет) — совет ведёт в ещё один отказ.
