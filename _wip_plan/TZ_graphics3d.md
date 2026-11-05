# ТЗ: модуль трёхмерной графики `graphics3d` — черновик на согласование (04.11)

Основание: концепт `concept_module_graphics3d.md`, арх `architecture_module_graphics3d.md` (v26.174), навыки `modules`
(+ `pitfalls.md`, `compress_additions.md`, `viewers.md`, `gui.md`), `content-modules`, `effectors`, `tools`,
`assertions`, концепт 110; поставка `3D_фасад_micro3d_3.zip` (либа micro3d 2026-11-04_2, фасад по разделам, команда
`blender`). Прецеденты кода — модули `images` (тулы, эффекторы, дверь хоста, просмотрщик) и `video_audio`
(многопроцессная работа в воркере, замок на машину).

## 0. Что в репо (согласовано 04.11)

| что | куда |
|---|---|
| пакет `micro3d/` + `LIB.toml` (шапка, `source_repo = "поставка micro3d 2026-11-04_2"`) | `modules/graphics3d/lib/micro3d/` |
| `README.md` либы, `ВОЗМОЖНОСТИ.md`, `NOTICE`, `LICENSE-OFL-1.1.txt` | `modules/graphics3d/lib/micro3d/` |
| фасад | `modules/graphics3d/.facades/_micro3dfacade.py` |
| наш подключатель | `modules/graphics3d/.facades/threed.py` (пометка `external-environment`; путь к либе; дверь шрифтов `set_host`) |
| команда `blender` | `modules/graphics3d/.safe_shell/blender.py`; её тесты — стендом в `tests/stand/graphics3d/` |

Не в репо: README фасада (пока), журналы поставки, картинки, промпты, проверки, исходник фасада частями.
Каждый свой md (навыки, отчёт, ТЗ) — показываю до коммита. Кладётся всё это вместе с первым заходом модуля.

## 1. Объём и заходы

По канону модуль — 45 тулов, ~30 эффекторов, 4 утверждения, фасад, команда, `.inference_politics`, `.compress`,
3 навыка, 3 роли, бекенд просмотрщика. Предлагаю четыре захода, у каждого — свой коммит, стенд и отчёт:

**Заход 1 — тип контента и «первый взгляд».** Каркас (`main.py`, `state.py`, `schema.py`, `settings.toml` с `#@`,
`limits.py`), либа и документы в репо, дверь шрифтов в процессе системы и в воркере (§2.1), общий предок сеансов
(запас работы `Homeostasis`, перехват `Micro3DWarning`), утверждение `scene.is_content`, анализаторы
`get_<подсказка>_tokens` (у всех десяти подсказок 3D), декодеры `decoder_model_<fmt>` и кодеры `encoder_model_<fmt>`,
кодеки EXR/HDR, `converter_model_views` и `converter_model_ascii_views` (маршрутизируемые), `.inference_politics/`,
`.compress/`, подключатель фасада, команда `blender`, тулы `scene_new`, `get_scene_info`, `import_model`,
`export_model`, `get_viewport_screenshot`. После него: агент может открыть любой файл модели, увидеть его видами,
выгрузить в другой формат, писать скрипты фасадом.

**Заход 2 — правка сцены.** `processor_model_apply` (все правки одним обработчиком со `steps`), `analyzer_model_measure`,
`analyzer_model_check`, утверждения `scene.measure`, `scene.check_clean`; тулы групп `scene_objects`, `scene_mesh`,
`scene_look`, `analyze_model`, `scene_check_settings`.

**Заход 3 — CAD и рендер.** Тулы `scene_cad`; `converter_model_render` / `_passes` / `_svg` / `_ascii` / `_text`,
многопроцессный рендер в воркере с замком на машину (§2.3), утверждение `scene.render_cost`; тулы `scene_render`,
`render_preview`.

**Заход 4 — для людей и ролей.** Навыки `how-to-model-3d`, `how-to-render-3d`, `how-to-cad-3d`; роли
`graphics3d.modeler` / `renderer` / `viewer` (разделы фасада — §2.5); публичная функция `render_scene_view`
(бекенд просмотрщика; фронтенд — при заходе GUI, канон §18); `about.toml` и субтитры `.gui` — тексты тебе на
согласование.

## 2. Как устроено (по канону, с привязкой к коду)

### 2.1 Дверь шрифтов (арх §3.2)

`micro3d.core.host.set_host(door)` — во всех процессах, где работает либа: в процессе системы — дверь на актах
`fs.*` с фильтром (только чтение, только `.ttf/.otf/.ttc/.otc`, только папка шрифтов ОС, Linux — вглубь, ссылка наружу
— отказ после разыменования); в воркере пула эффекторов и в воркере песочницы TyphonHeavy — тот же фильтр напрямую в ОС
(код внешней среды, помеченный). Образец — `modules/images/host.py` и `fontgate`. ⚠ Всё, что дверь отдаёт слою
защиты (вид файла, число имён, путь после разыменования), — настоящими значениями из мира (`pitfalls` §0з).

### 2.2 Сцена между вызовами — версиями (арх §6, §7.0)

Тул получает `scene` текстом (имя вложения или путь), читает файл актами `fs.*` (виртуальные точки модуля файлов
работают сами), правку делает одним шагом `processor_model_apply` в пуле, новую версию отдаёт тем же видимым именем,
отчёт действия — текстом ответа. Версии с одним именем — как задумано каноном: `/mnt/feed/<имя>` берёт свежую,
`.compress` заменяет старые картинкой видов.

### 2.3 Многопроцессный рендер (арх §3.1, §13)

Внутри воркера пула, пулом либы как есть (временное исключение до релиза: процессы, общая память, `pickle`). Один
многопроцессный рендер на машину — замок на файле ОС, общий для машины, ожидание квантами с проверкой «процесс системы
жив» — как декод у `video_audio` (арх видео, v26.159). `[render].max_processes` — по правилу знаков, ядра —
`kernel_local_cpu_count` один раз в `init`.

### 2.4 Чего модуль не делает

Акты не регистрирует, не затеняет, подписок нет, оповещений нет (отказы и предупреждения либы — текстом агенту),
состояния в снимке нет (`None` везде), все тулы — РЕСТАРТ, `external=True`, метки потоков `filesystem` в обе стороны,
доводчика `processor_model_fit` нет (моделей с восприятием 3D нет).

### 2.5 Роли и разделы фасада

Разделы фасада (ответ сессии фасада 04.11): обзор 10 тыс. знаков; `cq_view` 7 / `cq_edit` 20, `bpy_view` 28 /
`bpy_edit` 56, `trimesh_view` 8 / `trimesh_edit` 14 тыс.; `check`, `files`, `settings`, `rare`. Роль ограничивает
аргумент `section` тула `describe_package` своими разделами. `bpy_edit` в 56 тыс. — решить в заходе 4 (резать или нет).

## 3. Решения владельца 04.11

1. Четыре захода, состав первого — как в §1.
2. Общее устройство масок (оси, поза, виды, английский отчёт, единицы, признаки файла) — отдельной либой, её пишет
   сессия фасада (письмо `letter_facade3d_shared_core.md`); тулы и фасад зовут одну правду.
3. Новая версия сцены — чанком в сообщении-ответе тула (текст отчёта + чанк, то же видимое имя), не файлом в
   `/mnt/results`. Правка канона — `CANON_EDITS_graphics3d_2026-11-04.md`.
4. Один многопроцессный рендер на машину — замок на файле ОС, как декод видео.

5. **Рендер видно по ходу работы** (заход 3). `converter_model_render` — потоковый на выходе (`output_stream=True`):
   промежуточные кадры по проходам (прогрессивный) и по тайлам (прочие), затем итоговый. Тулы рендера (`render_scene`,
   `render_passes`, `render_turntable`) держат в своей ленте одно сообщение-превью (последний кадр + доля готового),
   заменяя его; итоговый кадр — ответ. Вид ноды `.gui/tool_views/render/` — превью и внизу процент готового; кнопка
   «хватит, беру как есть» (`api.post` → тул останавливает рендер после текущего шага и отдаёт что есть). Настройка
   `[render].show_progress` (bool, умолчание `true`): `false` — эффектор промежуточных кадров не отдаёт, только
   итоговый. Нужно от либы (письмо `letter_micro3d_render_progress.md`): накопленный кадр в наблюдателе прогрессивного,
   кадр по тайлам у остальных.

Зависимость: тулы первого захода (`get_scene_info`, `import_model`, `export_model`, `get_viewport_screenshot`) и
конвертеры видов стоят на общей либе масок (виды, оси, отчёт). До неё в заходе 1 можно делать каркас, либу в репо,
дверь шрифтов, распознавание, токены, кодеки, кодеки EXR/HDR, подключатель фасада, команду `blender`,
`.inference_politics`, `.compress`.

## 4. Состояние на 05.11 (перед сжатием контекста) — ЧТО СДЕЛАНО / ЧТО ОСТАЛОСЬ

Владелец: первый заход коммитим ЦЕЛИКОМ (5 тулов включительно). В репо 3D пока НЕ закоммичен (лежит в рабочем дереве:
`modules/graphics3d/`, `tests/stand/graphics3d/`, правка `tools/license_exclude.txt` — шрифты micro3d под OFL).
При коммите чужих областей 3D парковать (mv в scratchpad/park) — иначе реестры его схватят.

### Сделано (стенд `tests/stand/graphics3d/` — зелёный: module, effectors, assertions, facade, commands, compress)
- либа `lib/micro3d/` (поставка «правки по линтеру», LIB.toml свой, README/ВОЗМОЖНОСТИ/NOTICE/OFL), копия `lib/fontgate`;
- `lib/micro3d_masks/` (поставка фасада 9) — **с моей временной правкой импорта** (`try: from .. import micro3d as _m
  except ImportError: import micro3d as _m`; `_виды_либы = _m.render.views`) во всех 5 файлах; письмо автору —
  `letter_facade3d_masks_import.md` (ещё не исполнено). Его `README.md` и `LIB.toml` (лишние поля license/author) —
  показать владельцу / поправить автору;
- каркас: `main.py`, `state.py`, `schema.py`, `settings.toml` (#@; `[render].show_progress/progress_every`, `[tokens]`),
  `host.py` (дверь шрифтов в процессе системы), `libdoor.py` (дверь без ядра: воркеры, песочница), `formats.py`,
  `measure.py`, `rawimage.py`, `snapshot.py` (TOOL_GROUPS = () — тулов пока нет);
- утверждение `scene.is_content`; эффекторы: `analyzer_model_is_content`, `analyzer_model_version_key`,
  `get_<подсказка>_tokens` ×11, кодеки `decoder/encoder_model_*`, `decoder/encoder_image_x_exr|vnd_radiance`,
  `converter_model_views` (6 видов, разметка деталей, имя файла, мета `graphics3d.manifest` / `graphics3d.views_of`),
  `converter_model_ascii_views`;
- `.facades/threed.py` (подключатель: lib в sys.path, `libdoor.install`), `.facades/_micro3dfacade.py` (поставка 9);
- `.safe_shell/blender.py`; `.inference_politics/graphics3d.toml`; `.compress/graphics3d.compress.toml`
  (фаза 1 REPLACE_EACH → виды, `except_latest_by` analyzer_model_version_key);
- сжатие: отбор `except_latest_by` — ЗАКОММИЧЕНО отдельно (`a2d96167`), правки канона —
  `CANON_EDITS_compress_except_latest_2026-11-05.md`;
- линтер по репо — 0 нарушений (на поставке 7+); лицензии — ок.

### Сделано 05.11, после сжатия контекста
- тулы `scene_new` (группа `scene_objects`) и `get_viewport_screenshot` (`scene_view`): `tools/common.py` (сцена по имени
  вложения восходящим поиском ядра или по пути: дверь ядра, иначе `read_binary_file_pf_async` модуля файлов; тип — по
  байтам; имя результата; отказы словами), `tools/scene.py`, `tools/view.py`, `texts.py` (ru/en), `limits.py`;
- эффекторы `generator_model_scene` и `converter_model_render` (режим тестового рендера) — `effectors/scene.py`;
- стенд `tests/stand/graphics3d/test_tools.py` (9 тестов), весь стенд модуля — 35 зелёных; линтер — 0 нарушений;
- правки канона — п.5 в `CANON_EDITS_graphics3d_2026-11-04.md`.
- ⚠ вопрос: отказ по вине входа внутри эффектора (нет камеры с таким именем, битый файл) ядро докладывает ERROR
  `effector_error` — агенту при этом уходит отказ словами (так же у модуля архивов). Решение владельца 05.11 — (а):
  оставить так; в отчёт — вопрос архитектору о «штатном отказе по вине входа» эффектора без доклада.

### Сделано 05.11 (поставка фасада 10: `micro3d_masks` 1.1.0)
- поставка: маски целиком (моя временная правка импорта снята — у автора `_lib.py`), фасад (форматы, оси файлов,
  текст сцены — через маски); паспорт масок — наш (без `license`/`author`), версия 1.1.0; либа micro3d — без изменений;
- кодеки на масках: `decoder_model_*` — `import_file` в новую сцену с запасом `Scene(limits=…)` (параметры `into`,
  `name`, `resources`, `location`, `rotation`), `encoder_model_*` — `export_file` (параметры `node`, `name`; сцена без
  контейнера — кодеком либы как раньше); отчёт кодека в мете — ещё и `text` по-английски; мета `graphics3d.root`,
  `graphics3d.file_name`; конвертеры видов и тестовый рендер читают чужой формат тоже под контейнер масок;
- `converter_model_text` (сцена текстом `scene_text` + отчёт чтения), `analyzer_model_references` (какие соседи нужны
  — кодек либы с записывающим резолвером, по кругам);
- тулы `get_scene_info`, `import_model`, `export_model` (`tools/files.py`); соседи по пути — только внутри папки
  главного файла;
- стенд — 43 зелёных (glb туда-обратно: центр на месте; glTF и OBJ по пути с соседями; отказы форматов); линтер — 0.

### Осталось в первом заходе
1. ~~Тулы `scene_new`, `get_viewport_screenshot`~~ — СДЕЛАНО (см. выше). Было записано:
   - тело тула либу в процессе системы НЕ зовёт (арх §7.0) → нужны эффекторы: `generator_model_scene` (новая пустая
     сцена с контейнером масок, `scene.unit`) — в каноне §9 его нет → правка канона; `converter_model_render` (режим
     тестового рендера: level SURFACE/POLYGON/OBJECT/MATERIAL, view/camera, max_size; манифест в мету);
   - `scene` — текст: без «/» → вложение по видимому имени восходящим поиском ядра (`MessagePredicate(chunk_name=…)`,
     навык §6а); с «/» → файл (`kernel_create_binary_chunk_from_file_async`, не найден → `read_binary_file_pf_async`
     модуля файлов по процедуре; образец — `modules/archives/tools/common.py::file_chunk`);
   - ответ — `Message((TextChunk(отчёт), чанк))`, чанк с хвостом имени исходной сцены (`kernel_copy_chunk_atomic` +
     `new_identifier_with_custom_tail`; ядро само поставит « (N)»); образец имени — `modules/images/tools/common.py`;
   - дескрипторы: external=True, метки `filesystem` в обе стороны, группы `scene_objects`/`scene_view`, таймаут 120,
     РЕСТАРТ; тексты ru/en.
2. ~~СДЕЛАНО 05.11~~ Ждали `micro3d_masks` от фасада (письмо `letter_facade3d_masks_2.md`): `import_file` / `export_file` (оси форматов
   Y-вверх: glTF, 3MF) и `scene_text` (английский `to_text`) → тулы `import_model`, `export_model`, `get_scene_info`;
   перевести на них и свои `decoder/encoder_model_*` (сейчас пишут «в осях либы», без контейнера масок).
3. ~~Настройка таблицы осей~~ — ОТЛОЖЕНО на заход 2 (решение владельца 05.11: маски сами запрещают верх не по
   вертикали, свободен только поворот вокруг неё; сейчас везде таблица по умолчанию).
4. Отчёт захода (`docs_ru/dev/TZ/reports/module_graphics3d_report.md`) — показать владельцу до коммита (md);
   правки канона 3D — `CANON_EDITS_graphics3d_2026-11-04.md` (дописать: generator_model_scene, except_latest_by в §6.3,
   имена версий «scene (N)» вместо «то же имя», micro3d_masks как общая либа);
   `APPENDIX_tool_timeouts` — уже есть строки.
5. Коммит по процедуре (маркер `tz = "graphics3d"`).

### Письма в работе
- фасад: `letter_facade3d_masks_import.md` (импорт от соседа), `letter_facade3d_masks_2.md` (импорт/экспорт/текст);
- либа: `letter_micro3d_axes_future.md` (Z вверх в либе — на будущее), `letter_micro3d_render_progress.md` (сделано);
  передать автору либы: `cad/select.py` — `at_max/at_min` у прямого ребра брать середину, а не `v_start`.
