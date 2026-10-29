<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Отчёт захода 2.2д — модуль инференса: баги первого живого запуска

ТЗ — `docs_ru/dev/TZ/TZ_phase2/TZ_phase2_02e_inference_first_launch.md`, согласовано владельцем 29.10.

## Сделано

1. **Семейства протоколов — классы** (§1). Базовый класс `Family` (`providers/families/family.py`), наследники
   `OpenAIChatFamily`, `DummyFamily`, реестр `family_of`. Развилок `if family == …` в телах актов больше нет: путь
   выбирает `driver` семейства (`http` — общий сетевой путь, `local` — дамми).
2. **Живой опрос** (§2): источники списка моделей `openai`, `lmstudio_v1`, `lmstudio_v0` (`catalogs.py`), поле диалекта
   `models_sources`, единый вид `ModelFacts`, слой (2) карточки — окно загруженной модели и модальности. Одна точка
   сборки карточки — `selection.info_of`: заменила пять повторов. Поставщик, который даёт сведения, опрашивается и
   при заданной модели. Запись оператора с чужим именем — `inference.model_override_unmatched`. Окончательный отказ
   запроса — список переспрашивается (решение владельца, §7 п.2).
3. **Подпись о конвертации** (§3) — `[render].converted_note` перед текстовой и нативной формой, если сменился формат.
4. **Размышления тегами** (§4) — `pipeline/reasoning_tags.py`, настройка `[thinking].tags`. Одинокий закрывающий тег
   переписывает уже записанное в чанк `thinking` одной заменой содержимого (`AnswerWriter._retag`).
5. **Фаза генерации** (§6) — `inference.phase` / `inference.phase_progress` в мете агента (`pipeline/phase.py`).
   Снимается в конце каждого круга генерации и при вливании снимка.
6. **Письма и правки канона.** Письмо сессии изображений: уменьшение при декоде и режимы ASCII. Сессия уже сделала
   это — коммит `6ec378f0`, влит. Письмо сессии GUI: фаза и `<think>`. Правки канона одним файлом «было/стало»
   переданы владельцу.

## Не сделано

- Прогресс префилла (`inference.phase_progress`): провода есть, но ни одно семейство его пока не даёт. Какие
  провайдеры отдают прогресс чтения контекста, не разведано.
- Подробная подпись от эффектора («ASCII-арт фото 4000×3000») — нужен договор с модулями контента.
- Ollama `/api/show` (окно и capabilities): для этого нужно семейство Ollama, его ещё нет.

## Вопросы архитектору

Нет. Решения приняты владельцем по ходу (§7 ТЗ).

## Что нашёл в канонах

Арх инференса §4.1 описывал слой (2) «живой опрос», а в коде его не было («впереди»). Отсюда окно 8k и слепая модель на
первом запуске. Правка §4.1 и соседних мест — в файле «было/стало».

## Новые имена

`Family`, `OpenAIChatFamily`, `DummyFamily`, `family_of`, `DRIVER_HTTP` / `DRIVER_LOCAL`, `ModelFacts`, `ModelSource`,
`OpenAIModels`, `LMStudioV1`, `LMStudioV0`, `sources_of`, поле диалекта `models_sources`, `selection.info_of` /
`live_facts` / `gives_facts` / `forget`, `ReasoningTags`, событие писателя `retag`, `pipeline/phase.py`, настройки
`[render].converted_note` и `[thinking].tags`, мета-ключи `inference.phase` и `inference.phase_progress`, оповещение
`inference.model_override_unmatched`. Готового под эти задачи в коде не было. Функции `serializer`, `delivers`,
`accepted_types`, `continues`, `parser_flags` и `parse_models` сняты — их заменили методы классов.

## Тесты

Новые тесты сначала падали на старом коде:
- `CatalogTest`;
- `LiveFactsTest`, `OverrideTest`, `UnmatchedOverrideTest`;
- `LiveSeeingModelTest`, проверки подписи в стенде политик;
- `test_reasoning_tags_stand`;
- `test_phase_stand`.

Стенд инференса — 274 теста, зелёный. Полный прогон — `python3 -m tests -v` после влития свежего `main`.

## Чеклист

Линтер `modules` и `tests` — без новых нарушений (99 прежних — `documents`). Табель модулей пересчитан. Заголовки
лицензий на месте. Сторож — чужих областей не тронуто. Имя модели — ни в одном артефакте.
