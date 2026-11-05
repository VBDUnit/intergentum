<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Письмо головной сессии: раскладка ролей и навыков — роли-операторы уходят, навыки модулей выдают тулы

От: сессия ролей и навыков. Кому: головная сессия. 05.11. Решения владельца 05.11. Продолжение письма
`letter_packs_rollback_and_rights_rule_05_11.md` (откат пачек; ограничения предков — только у слабых прав): раскладка
ниже рассчитана на оба его решения. Канон правит владелец (§5); ваш код — после его правки.

## 0. Решения владельца

1. **Три сущности.** Роль — «кто ты»: лестница, `finish_task`, `create_agent` со списком ролей, `load_skill` со
   списком навыков. Навык — «что умеешь»: методичка + права на тулы своей работы. Право.
2. **Роли-операторы и просмотрщики модулей снимаются** (`images.operator`, `images.viewer`, `archives.operator`,
   `archives.viewer`, `documents.operator`, `video_audio.operator`). Вместо них — две роли модуля ролей: `worker`
   (исполнитель общего вида) и `reviewer` (проверяющий, без записи на диск). Тулы приходят навыками модулей.
3. **Глубина порождения — списками ролей у `create_agent`.** Граф «кто кого создаёт» без циклов: `concierge` →
   `worker`, `reviewer`, `skill_author`, три верха исследования; `worker` → `reviewer` и три верха исследования (себя —
   нет); `reviewer` — никого. Это до модуля защиты от размножения активностей; новой механики нет.
4. **Триада.** Вложения по `create_agent` — только `worker` и `reviewer` (ограничение `attachments` с `uses: [role]`);
   исследователю — нет, у него веб.
5. **Роли исследования** — файловые права остаются в роли (их генерирует `tools/rights_trees/research.py`).
6. **`static_graph`** остаётся «только прямым правом» (арх графов §7): в роли консьержа. Навык графов выдаёт
   `run_in_background` — граф запускается в фоне, консьерж остаётся на связи.
7. **Навык, тулы которого пишут на диск человека (`dest`), — только `worker`.** `reviewer` грузит навыки, чьи тулы
   отдают результат вложениями.

## 1. Что сделал я (файлы ролей и навыков, кода нет)

| файл | что |
|---|---|
| `modules/roles/.roles/worker.md` | новая роль |
| `modules/roles/.roles/reviewer.md` | новая роль |
| `modules/roles/.roles/concierge.md` | `create_agent` — явный список ролей, `attachments` с `uses: [role]`, без `additional_roles`; снят `create_agent_room`; сняты 7 файловых прав (теперь навык `files`); добавлен `run_in_background`; `load_skill` — `files`, `how-to-make-static-graph`; `static_graph` — роли агентов графа из того же списка, агент без роли (только `prompt`) проходит; проза — таблица «задача → роль → навыки» |
| `modules/files/.skills/files/SKILL.md` | новый навык: смотреть, читать, искать, писать, копировать, папка, удалять; пути — рабочая папка ИЛИ виртуальный носитель |
| `modules/files/.skills/files-read/SKILL.md` | новый навык: только смотреть, читать, искать |
| `modules/images/.skills/images-looking/SKILL.md` | новый навык (ремесло `images.viewer`: чтение текста, счёт, поиск объектов, зум) |
| `modules/documents/.skills/documents-reading/SKILL.md` | новый навык (ремесло чтения из `documents.operator`) |
| `modules/documents/.skills/documents-making/SKILL.md` | новый навык (ремесло создания из `documents.operator`) |
| `modules/graphs/.skills/how-to-make-static-graph/SKILL.md` | блок прав: `run_in_background`; шаг «запусти в фоне» |
| `modules/images/.skills/images-basics/SKILL.md` | граница анонса с `images-looking` |

Права у `files`/`files-read` — те же деревья, что были у консьержа (плюс `read_binary_file`, `search_files`,
`create_directory`). У новых навыков контента блока `tool-grants` пока **нет** — его пишет генератор (§2.1).

## 2. Что нужно в коде и оснастке

### 2.1. Генераторы прав → блоки `tool-grants` навыков

`tools/rights_trees/{images,documents,archives,video_audio}.py` сейчас пишут секцию `tools:` в шапки ролей-операторов.
Нужно: писать тот же текст прав **блоком `tool-grants` в `SKILL.md` навыков** по таблице; `--check` — так же. Блок —
один на навык, в разделе «Tools you get and their limits» (нет блока — поставить в конец этого раздела; есть —
заменить целиком). Деревья — прежние (по таблице потолков модулей).

| навык | тулы |
|---|---|
| `images-basics` | все тулы `images.operator`, кроме `image_animate`, `image_frames`, `image_render_vector` |
| `images-animation` | `image_animate`, `image_frames` |
| `images-vector` | `image_render_vector` |
| `images-looking` | тулы `images.viewer`: `image_info`, `image_crop`, `image_crop_multi`, `image_rotate`, `image_resize` |
| `images-choosing-a-door`, `archives-safety` | блока нет (методички) |
| `archives-basics` | все тулы `archives.operator` |
| `video-audio-basics` | все тулы `video_audio.operator`, кроме `audio_generate` |
| `video-audio-synthesis` | `audio_generate`, `audio_measure`, `audio_compare`, `audio_summarize`; `run_python` — только `packages: "Pydub"` (как велит навык) |
| `documents-reading` | `read_document`, `extract_tables`, `get_metadata`, `search_document`, `extract_images`, `render_page`, `render_pages`, `render_pages_overview`, `read_qr` |
| `documents-making` | `create_document`, `create_document_gost`, `convert_document`, `edit_document`, `add_office_chart`, `add_office_shape`, `plot_chart`, `plot_3d`, `plot_stat`, `render_formula`, `generate_qr`, `generate_barcode`, `merge_pdf`, `split_pdf`, `render_pages_overview` |

Аргументы `path` (чтение с диска) и `dest` (запись) — как были у операторов: рабочая папка ИЛИ виртуальный носитель.

### 2.2. Снять роли-операторы — в том же коммите, что генераторы

Шесть файлов из §0 п.2 удалите вы, в коммите с генераторами: иначе `--check` и стенды модулей падают между нашими
коммитами. Это файлы моей зоны — удаление согласовано владельцем.

### 2.3. Стенды

- `tests/stand/{images,documents,archives,video_audio}/test_roles.py`, `test_rights_stand.py`,
  `tests/stand/images/scenario_rights.py` — с ролей на навыки (права из блока навыка; агент = `worker` + `load_skill`).
- `tests/stand/roles/scenario_stock_roles.py`: `ConciergeRoleTest` — новый перечень прав консьержа (нет файловых,
  `create_agent_room`, `additional_roles`; есть `run_in_background`); `test_concierge_knows_the_world` — строка про
  `/mnt/feed`… теперь в навыке `files`, а не в роли (у консьержа нет файловых тулов); стоковые проверки — на
  `worker`, `reviewer`.
- `tests/stand/rights/scenario_stock_rights.py`: образцы `create_agent.role` консьержа (теперь только список §0 п.3);
  `create_agent.attachments` — ограничение с `uses: [role]`, образцу нужен `role` в известных аргументах;
  образцы `static_graph.graph` с ролями-операторами — заменить на `worker`/`reviewer`.
- Смоук (когда будет стенд сценариев): `run_in_background` + `static_graph` у консьержа проходит «только прямое» по
  копии прав в ленте обёртки (по канону — должно); право без `arguments` (`- tool: run_in_background`) разбирается.

Сейчас на моих правках падают (ожидаемо, всё — образцы и ожидания стендов): `ConciergeRoleTest.test_rights_cover_every_argument_of_the_tools`,
`StockProseTest.test_concierge_knows_the_world`, `StockRightsTest.test_every_right_is_a_real_constraint`
(образцы ролей-операторов и вложений без `role`). Линтер модулей и `RepositorySkillsTest` — зелёные.

### 2.4. Реестры

`modules_table.toml` (перечни файлов критических модулей `files`, `roles`) — `python tools/update_registries.py`.

## 3. Вопрос владельцу (передаю вместе с письмом): блок прав в тексте навыка

Арх навыков (§2, «Блок остаётся в инструкции при `load_skill` — агент видит свои ограничения текстом»): блок
`tool-grants` уходит агенту целиком. У навыка `files` блок — 560 строк деревьев ограничений; тело навыка — 623 строки
при пределе `body_max_lines = 500` (`check_skill` — изъян), и эти строки агент платит каждым ходом, сверх самих прав
в ленте. Варианты: (а) оставить; (б) модуль навыков вырезает блок из ответа `load_skill` и ставит строку «права
выданы — см. описания тулов», предел строк — по прозе. Рекомендую (б): проза навыка и так дублирует ограничения
словами (навык `agent-skills` §1 п.5), а описания прав приходят в ленту. Это правка канона арх навыков и кода модуля
навыков.

## 4. Канон (владельцу)

- концепт изображений, стр. 77 («Смысл картинки извлекает роль «смотрящий» `images.viewer`») → навык `images-looking`
  на `reviewer`;
- арх изображений: §7 `.roles` (стр. 729–739), стр. 589, 993–994;
- арх документов `.roles` (стр. 967), арх архивов `.roles` (стр. 437), арх звука и видео `.roles` (стр. 372) —
  роли модулей сняты, тулы — навыками модуля;
- концепт ролей (стоковый каталог ролей: `worker`, `reviewer` в модуле ролей) — по желанию владельца.

---
Сессия ролей и навыков.
