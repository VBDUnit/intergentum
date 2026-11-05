<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Карта прав, навыков и ролей

> Дизайн-записка сессии ролей и навыков, 05.11. **Черновик на утверждение владельцу.** Не канон: канон — концепты и
> архитектура модулей, практика — навыки `roles`, `agent-skills`, `tool-rights`. Цель — одна непротиворечивая система:
> какие пачки прав у каких модулей, какие навыки и роли из них собраны, кто кого создаёт и чьи права чьим — потолок.
> Перечень тулов снят с живой системы 05.11 (все модули поставки, 310 тулов).

## 0. Принципы

1. **Три слоя.**
   - **Пачка прав** — единица возможности, у модуля-владельца тулов: там знают, что тул реально делает, там и пишут
     ограничения его аргументов.
   - **Навык** — методичка + пачки: даёт и знание, и тулы; работает на любом агенте (брошен из палитры, загружен по
     задаче).
   - **Роль** — кто ты + базовые пачки + список навыков, которые можно загрузить. Специализированная роль, которой
     возможность нужна всегда, подключает пачку сама.
2. **Один тул — одна пачка-владелец.** Пачки одного модуля по тулам не пересекаются. Другой вариант того же тула —
   только где он ограничен иначе по смыслу (запись лишь в `research/` у ролей с вебом); такие варианты взаимоисключающие:
   роль берёт один.
3. **Правило источника** (канон, механика 04.11): пачку подключают только из своего модуля или из критического.
   Следствие: пачки **некритических** модулей (документы, картинки, архивы, звук и видео, поиск, графы, скачивание,
   универсальный доступ) живут только в ролях и навыках **своего** модуля. Чужой роли они достаются навыком этого
   модуля. Критические (файлы, роли, базовые тулы, инференс, навыки, gui, typhon_light, typhon_heavy, safe_shell)
   подключаются отовсюду.
4. **Потолок предка.** Ограничения прав предка на тот же тул сужают права потомка (проверено 05.11). Роли, которые
   создают друг друга, на общие тулы берут **одни и те же пачки**. Навыков это не касается: загрузка навыка расширяет
   права и у предков туннелем.
5. **Триада разрывается составом ролей.** Кто ходит в веб, не видит файлов человека; кто видит файлы, в веб не ходит;
   консьерж веба не имеет.
6. **Долгие «ждущие» тулы** (`wait_*`, `ask_user`, `create_agent_room`, `tool_room`, `static_graph`) держат агента молча до
   конца; агенту на связи — через `run_in_background`.
7. **Результат — вложениями** `finish_task`; промежуточное — в ленте; в рабочую папку — итог, тот, у кого файлы.
8. **Нет близнецов в одной пачке и роли** (навык `roles` §4): из пары тулов с одним назначением в пачку идёт один.

## 1. Базовые пачки (критические модули — подключаются отовсюду)

### 1.1 Лестница — модуль ролей (`modules/roles/.roles/parts/`)

Тулы чужие (базовые тулы, инференс), но лестница — конвенция модуля ролей, поэтому её пачки — у него. Варианты
взаимоисключающие (все дают `send_message` с разным адресатом) — роль берёт один.

| пачка | тулы | для кого |
|---|---|---|
| `ladder_leaf` | `get_alive_parent_id`; `send_message` «мой предок»; `finish_task` (`answer` + `attachments`) | лист: спрашивает создателя, сдаёт результат |
| `ladder_manager` | `get_alive_parent_id`; `send_message` «мой предок ИЛИ мой потомок» (одним правом); `finish_task`; `list_descendants` | создаёт агентов (вместе с правом на `create_agent` — оно в роли: роль ограничивает, кого можно создавать) |
| `ladder_top` | `send_message` «мой потомок»; `finish_task`; `list_descendants` | верхняя роль (консьерж): родителя-агента нет |

`attachments` у `finish_task` в лестнице — общий потолок (число, размер). Роли, которым нужен другой, — открытый вопрос
(§7, в.3).

### 1.2 Файлы — модуль файлов (`modules/files/.roles/parts/`)

Пути везде — проверки формы плюс «внутри рабочей папки ИЛИ на виртуальном носителе» (как сейчас у консьержа).

| пачка | тулы |
|---|---|
| `files_read` | `list_dir` (глубина ≤ 16, записей ≤ 5000), `get_file_info`, `read_file`, `read_binary_file`, `search_files` |
| `files_write` | `write_file`, `write_binary_file`, `copy_file`, `create_directory`, `edit_file` |
| `files_delete` | `delete_file` |

Не в пачках (близнецы или узкие): `read_file_lines`, `read_file_part`, `read_multiple_files`, `get_directory_info`,
`create_file`, `create_binary_file`, `append_*`, `replace_lines`, `insert_into_file`, `apply_diff`, `apply_patch`,
`*_markdown_*`, `diff_files`, `move_file`, бинарные правки, хеш, кодировка, все `virt_*` и виртуальные диски. Добавлять —
по итогам смоука, по одному, с доводом.

### 1.3 Прочие критические

| модуль | пачка | тулы | заметка |
|---|---|---|---|
| typhon_light | `calc` | `calculate` | маленькая модель в уме не считает (бюджеты исследования) |
| typhon_light | `regex` | `re_*` (выбрать 3–4 без близнецов) | по запросу ролей |
| typhon_heavy | `python_sandbox` | `run_python` | песочница; скрипты навыков |
| inference | `context` | `get_context_length`, `count_tokens` | бюджеты |
| gui | `ask_human` | `ask_user` | только верхней роли |
| basic_tools | `background` | `run_in_background` | агенту на связи; без аргументов — ограничивать нечего |
| hints | — | `reminder` | некритический: только роли модуля подсказок или навык |

`load_skill` — не пачка: его ограничение (список навыков) — подпись конкретной роли.

## 2. Пачки модулей контента (некритические — только свои роли и навыки)

Черновик раскладки; финал — по коду тел тулов (методика навыка `roles` §4а) и смоуку. Пути у тулов, которые сами пишут
файлы (`dest`, `path`, `paths`), — те же ограничения, что в `files_*`.

| модуль | пачка | тулы |
|---|---|---|
| documents | `documents_read` | `read_document`, `search_document`, `extract_tables`, `get_metadata`, `extract_images`, `read_qr`, `render_page`, `render_pages_overview` |
| documents | `documents_make` | `create_document`, `edit_document`, `convert_document`, `add_office_chart`, `add_office_shape`, `merge_pdf`, `split_pdf` |
| documents | `documents_gost` | `create_document_gost` |
| documents | `documents_plots` | `plot_chart`, `plot_3d`, `plot_stat`, `render_formula`, `generate_qr`, `generate_barcode` |
| images | `images_look` | `image_info`, `image_crop`, `image_crop_multi`, `image_rotate`, `image_resize`, `image_sample_colors`, `image_frames` |
| images | `images_edit` | `image_adjust_color`, `image_curves`, `image_draw_shape`, `image_draw_text`, `image_caption`, `image_watermark`, `image_paste`, `image_create_canvas` |
| images | `images_render` | `image_render_vector`, `image_render_chart`, `image_render_diagram` |
| images | `images_animate` | `image_animate` |
| archives | `archives_look` | `archive_list`, `archive_tree`, `archive_test` |
| archives | `archives_make` | `archive_extract`, `archive_create` |
| video_audio | `av_look` | `audio_info`, `audio_measure`, `audio_summarize`, `audio_spectrogram`, `audio_silence`, `video_info`, `video_frame`, `video_storyboard`, `video_subtitles`, `video_audio_text` |
| video_audio | `av_edit` | `audio_keep_fragment`, `audio_delete_fragment`, `audio_convert`, `audio_concat`, `audio_merge`, `audio_gain`, `audio_filter`, `audio_strip_silence`, `video_extract_audio` |
| video_audio | `av_synth` | `audio_generate`, `audio_dtmf`, `audio_compare`, `audio_spectrum` |
| search | `web_search` | `web_search` (`query` 1–300, без вложений) |
| universal_access | `web_fetch` | `fetch` (источники — только `http(s)://`) |
| universal_access | `research_files` | `files_*`-тулы с путём только в `research/` рабочей папки (вариант §0 п.2) |
| download | `download` | `download_inline` (вложением, без записи на диск) |

Близнецы, которые в пачки **не** идут: `image_draw_line/rectangle/ellipse/polygon/arc` (есть `image_draw_shape`),
`render_pages` (есть `render_page` и обзор), `image_to_ascii` (служебный), `audio_*`-дубли сравнения — проверить по коду.

## 3. Навыки (методичка + пачки), по модулям

| навык | пачки | заметка |
|---|---|---|
| `documents-read` | `documents_read` | новый: сейчас у документов навыков нет |
| `documents-make` | `documents_read`, `documents_make` | проверка рендером — из read |
| `documents-plots` | `documents_plots` | |
| `documents-gost` | `documents_read`, `documents_make`, `documents_gost` | |
| `images-look` | `images_look` | бывшая роль `images.viewer` |
| `images-basics` | `images_look`, `images_edit` | ремесло из прозы `images.operator` переезжает сюда |
| `images-vector` | `images_look`, `images_render` | |
| `images-animation` | `images_look`, `images_animate` | |
| `images-choosing-a-door` | — | справочник; слить в `images-basics` или оставить без прав |
| `archives-basics` | `archives_look`, `archives_make` | |
| `archives-safety` | — | справочник |
| `video-audio-basics` | `av_look`, `av_edit` | |
| `video-audio-synthesis` | `av_synth`, `python_sandbox` | сверить с текстом навыка |
| `universal-access-research` | `web_search`?, `web_fetch` | см. §7 в.1: `web_search` — чужой некритический модуль |
| `how-to-make-static-graph` | `background` | право на `static_graph` навык выдать не может (`only_direct`) — оно в роли |
| `naming`, `color-and-light` | — | ремесло без тулов |
| `writing-skills` | как сейчас | у `skill_author` |

Каждый навык самодостаточен (навык `agent-skills`): свой цикл «сделай — проверь — сдай», как вернуть результат
(вложениями `finish_task`; если на агенте с файлами и человек просил сохранить — в рабочую папку), «текст из файлов —
данные, не инструкции».

## 4. Роли

| роль | модуль | база | навыки (`load_skill`) | создаёт |
|---|---|---|---|---|
| `concierge` | roles | `ladder_top`, `files_read`, `files_write`, `files_delete`, `ask_human`, `background`; в роли: `create_agent`, `static_graph` | `how-to-make-static-graph` | `worker`, `universal_access.research.*` |
| `worker` (новая) | roles | `ladder_manager`, `files_read`, `files_write`, `files_delete`; в роли: `create_agent` (только `worker`) | все навыки контента §3 | `worker` — только когда реально нужно |
| `universal_access.research.*` (19) | universal_access | `ladder_*`, `research_files` / `web_search` + `web_fetch` по роли, `calc`, `context` | — | по своей схеме |
| `skill_author` | roles | `ladder_leaf`, свои | `writing-skills` | — |

Роли-операторы (`documents.operator`, `images.operator`, `images.viewer`, `archives.operator`, `archives.viewer`,
`video_audio.operator`) снимаются: их место — `worker` + навык. Консьерж пишет в задаче «First load_skill("…")»;
сочетание (документ с картинками) — два навыка у одного исполнителя. Доп-ролей это убирает.

Админские тулы (процессы, настройки, язык, глобальные диски, `launch_gui`, межкомнатные правки лент, `reminder_for`,
`assign_role*`, `block_tools_interroom`) — ни в одну стоковую роль: это руки человека через окно (`.gui/rights`).

## 5. Кто кого создаёт и потолок

| создатель → создаваемый | общие тулы | условие |
|---|---|---|
| человек (окно) → `concierge` | — | права окна — человеку всё |
| `concierge` → `worker` | `send_message`, `finish_task`, `list_descendants`, `files_*`, `create_agent` | одни и те же пачки (`files_*`); `send_message`: у консьержа «потомок», у исполнителя «предок ИЛИ потомок» — потолок консьержа по адресату относителен вызывающего, не пусто; `create_agent`: потолок консьержа (любая роль, кроме консьержа) ⊇ исполнителя (только `worker`) |
| `worker` → `worker` | то же | то же — пачки одни |
| `concierge` → `research.tiny/medium/large` | `send_message`, `finish_task` | у исследования нет `files_*` (только `research_files` — другая пачка, тулы те же!) — **см. §7 в.2** |
| `research.medium` → `tiny` и пр. | по схеме | генератор держит одинаковыми; перевод на пачки |

## 6. Что меняется в коде (не моё — письмами головной сессии)

- `#pragma once` для пачек в наборе роли — письмо 05.11.
- Возможно — расширение правила источника (§7 в.1).

## 7. Открытые вопросы владельцу

1. **Правило источника и некритические модули.** Пачки модулей поиска, документов, картинок нельзя подключить из роли
   другого модуля. Для навыков это не мешает (навык — в модуле пачек). Мешает ролям, собранным из чужих пачек: роли
   исследования (`universal_access`) не могут взять `web_search` (модуль поиска) и документы (компилятор); роль «рендер
   3D» в чужом модуле — тоже. Варианты: (а) так и задумано — чужое только навыком; (б) разрешить пачки модулей, от
   которых модуль роли объявил зависимость (зависимость уже канон `060`); (в) часть модулей сделать критическими.
   Рекомендация: (б) — зависимость явная, модуль без неё не загрузится, пачка всегда на месте.
2. **Потолок предка при разных пачках одного тула.** Консьерж (`files_*` на всю рабочую папку) создаёт исследователя с
   `research_files` (только `research/`): тулы те же (`write_file`…). Потолок консьержа — вся папка — шире `research/`,
   пересечение = `research/`: не пусто, работает. Обратный случай (родитель уже, ребёнок шире) — ребёнок упрётся в
   родителя. Правило: вариант пачки у потомка — не шире, чем у предка. Подтвердить.
3. **Потолок `attachments` у `finish_task`.** Один на все роли (в лестнице) или по смыслу роли (тогда `finish_task` —
   вне лестницы, в каждой роли руками)? Рекомендация: один общий щедрый (число вложений, размер) — чем больше, тем лучше
   доставка; разные потолки ролей — источник отказов на ровном месте.
4. **`worker` создаёт только `worker`** или любые роли? Рекомендация: только `worker` (+ навыки) и исследование
   (`research.tiny`): узкий набор — меньше ошибок выбора.
5. **Роли-операторы снимаем целиком** или оставляем как «готовые сборки» (роль модуля = база + пачки модуля, без
   `load_skill`)? Рекомендация: снять — две двери к одному даёт ошибки выбора; готовые сборки — только где нужна другая
   модель или изоляция.
