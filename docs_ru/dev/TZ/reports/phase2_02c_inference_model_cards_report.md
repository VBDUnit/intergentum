<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Отчёт захода 2.2в — карточная база моделей: рекомендованная выборка производителя

Ветка `claude/zen-albattani-djtg2t`. ТЗ — `docs_ru/dev/TZ/TZ_phase2/TZ_phase2_02c_inference_model_cards.md`; канон v26.59
(арх инференса §4.1, §7.1а, §8, §13, §18). Маркер — `area = "modules"`, `tz = "TZ_phase2_02c_inference_model_cards"`.
Коммиты: `1c0653b` (ТЗ и маркер, до кода), `891bcc9` (код, данные, тесты).

## Сделано

- **Встроенная база** `modules/inference/data/models.toml`: массив `[[cards]]`, у карточки `match` (шаблоны имени, нижний
  регистр, с `*` впереди — поставщики пишут `qwen/qwen3-8b`, `qwen3:8b`, `unsloth/Qwen3-8B-GGUF`), `source` (адрес
  официальной карточки производителя, обязателен), `note`, `sampling` (имена и диапазоны — `data/sampling.toml`).
  Выигрывает первая подошедшая карточка, частное — выше общего. 19 карточек, 9 производителей (таблица источников ниже).
- **Пользовательские файлы** `[knowledge].card_files` (абсолютные пути, умолчание пусто) — стоят раньше встроенной базы.
- **Запись оператора про модель** — `[models.<имя>].sampling`.
- **Загрузка** в `init` (`providers/knowledge.py::load_cards`, акт `fs.file.read`): неизвестное поле, неизвестный
  параметр, значение вне диапазона, пустой `match`, нет `source` — ошибка загрузки с файлом и номером карточки; записи
  оператора проверяются там же. Шаблоны — деревьями утверждения ядра `str.matches_wildcard`, построенными один раз.
- **Слитая карточка** `ModelInfo`: `sampling` (запись оператора поверх карточки), `sampling_sources` (`model` | `card`),
  `card_source` (адрес карточки).
- **Слои выборки** (`build/sampling.py`): регулировка → `[providers.*].sampling` → `ModelInfo.sampling` → не
  передаётся; надбавка и кламп — как были. Значение из карточки, отрезанное белым списком диалекта, уходит молча
  (предупреждение — только за регулировку агента).
- **`inference_get_effective`**: источники `model` и `card`. **GUI**: `base` параметра — с учётом записи оператора и
  карточки; подсказка свитка «Сэмплинг» говорит, откуда база.
- Попутно: подсказка `[sampling].delta_snap` в `settings.toml` писала про удаление ключа меты — после 2.2б это неправда,
  исправлена («затухшая надбавка меньше по модулю — считается нулём»).

### Источники наполнения

Ресерч шёл агентом; сайт Hugging Face из этой среды недоступен (прокси), поэтому часть значений сверена по репозиториям
производителей на GitHub (✓), часть — по выдержкам поиска с официальных страниц Hugging Face (≈, без открытия страницы).

| Карточка | Значения | Сверка | Источник |
|---|---|---|---|
| Qwen3-Coder | t 0.7, top_p 0.8, top_k 20, rep 1.05 | ≈ | huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct |
| Qwen3 …-Instruct-2507 | t 0.7, top_p 0.8, top_k 20, min_p 0 | ✓ | github.com/QwenLM/Qwen3 (quickstart.md) |
| Qwen3 …-Thinking-2507 | t 0.6, top_p 0.95, top_k 20, min_p 0 | ✓ | там же |
| QwQ | t 0.6, top_p 0.95, top_k 40, min_p 0 | ✓ | github.com/QwenLM/QwQ |
| Qwen3 (гибрид) | t 0.6, top_p 0.95, top_k 20, min_p 0 — режим размышлений | ✓ | github.com/QwenLM/Qwen3 (quickstart.md) |
| DeepSeek-R1-0528 | t 0.6, top_p 0.95 | ≈ | huggingface.co/deepseek-ai/DeepSeek-R1-0528 |
| DeepSeek-R1 | t 0.6, top_p 0.95 | ✓ | github.com/deepseek-ai/DeepSeek-R1 |
| DeepSeek-V3.1 | t 0.6, top_p 0.95 | ≈ | huggingface.co/deepseek-ai/DeepSeek-V3.1 (generation_config.json) |
| DeepSeek-V3 | t 0.3 | ≈ | huggingface.co/deepseek-ai/DeepSeek-V3-0324 |
| Llama 3.1–3.3 Instruct | t 0.6, top_p 0.9 — умолчания эталонного кода | ✓ | github.com/meta-llama/llama-models (generation.py) |
| Mistral Small 3.x | t 0.15 | ≈ | huggingface.co/mistralai/Mistral-Small-3.2-24B-Instruct-2506 |
| Mistral Nemo | t 0.3 | ≈ | huggingface.co/mistralai/Mistral-Nemo-Instruct-2407 |
| Devstral | t 0.15 | ≈ | huggingface.co/mistralai/Devstral-Small-2507 |
| Magistral | t 0.7, top_p 0.95 | ≈ | huggingface.co/mistralai/Magistral-Small-2509 |
| gpt-oss | t 1.0, top_p 1.0 | ✓ | github.com/openai/gpt-oss |
| Phi-4-mini-flash-reasoning | t 0.6, top_p 0.95 | ≈ | huggingface.co/microsoft/Phi-4-mini-flash-reasoning |
| Phi-4-mini-reasoning | t 0.8, top_p 0.95 | ≈ | huggingface.co/microsoft/Phi-4-mini-reasoning |
| Phi-4-reasoning (и plus) | t 0.8, top_p 0.95, top_k 50 | ≈ | huggingface.co/microsoft/Phi-4-reasoning |
| GLM-4.6 | t 1.0 | ≈ | huggingface.co/zai-org/GLM-4.6 |

Не внесены (совет не подтверждён страницей производителя или его нет): Qwen2.5 и Qwen2.5-Coder, Gemma 3, GLM-4.5,
Phi-4 и Phi-4-mini-instruct.

## Не сделано

- Окно, максимум ответа, модальности, цены из карточной базы; слой (2) живого опроса; пробинг — следующие заходы (ТЗ
  §1.2).
- Строки «≈» не открыты глазами на Hugging Face: из этой среды сайт закрыт. Сверить можно открыв адреса из таблицы.

## Вопросы архитектору

1. **Учитывать ли карточку модели при «закрепить умолчание» и при запечатлении на рождении.** *Что это:* у агента можно
   закрепить параметр значением по умолчанию (отмена регулировки в режиме «умолчание») или запечатлеть все параметры
   при рождении (флаг `imprint_on_birth`). *Как сейчас:* закрепляется умолчание из настроек провайдера; рекомендация
   из карточки модели не закрепляется. Пример: у провайдера температура не задана, у модели Qwen3 карточка советует
   0.6 — «закрепить умолчание» температуры сейчас откажет («умолчания нет»), запечатление температуру не запишет.
   *Варианты:* (а) оставить — карточка живёт как слой и меняется вместе с моделью: агент, переехавший на другую
   модель, сразу получит её рекомендацию; (б) закреплять и карточку — агент навсегда запомнит 0.6, даже если потом
   отвечает другая модель; к тому же при рождении модель бывает ещё не известна (пустая модель провайдера значит
   «первая из списка поставщика», а спросить поставщика из обработчика рождения нельзя). *Рекомендую (а).*
   **Вердикт 20.10: (а)** — оставлено как есть.

## Что нашёл в канонах

- Арх инференса §13 и §14а называют настройку памяти неудачного опроса `[knowledge].discovery_failure_ttl_sec`, а в
  коде с захода 2.2 (вердикт 3 (б)) она `[knowledge].models_failure_ttl_sec`. Какая сторона права — не решаю: либо
  строку канона поправить под код, либо код переименовать под канон (переименование ломает файлы настроек
  операторов, у кого ключ уже задан).
- Арх §13 говорит про `[knowledge].*` «пути карточек, live discovery вкл, probing вкл»; сделан один ключ —
  `card_files` (список путей). Строку канона дописать.

## Новые имена

- `providers/knowledge.py`: `Card` (`fits`), `load_cards`, `card_of`, `check_sampling`, `CARDS_FILE`, `CARD_FIELDS`,
  `SOURCE_MODEL`, `SOURCE_CARD`; поля `ModelInfo.sampling` / `sampling_sources` / `card_source`; `model_info(…, cards)`.
- `state.CARDS`; настройки `[knowledge].card_files`, `[models.<имя>].sampling` (`schema.KnowledgeSettings`,
  `ModelSettings`); файл данных `data/models.toml`.
- Готового не было: таблицы-данные модуля читались по образцу `load_dialects`; сопоставление — утверждением ядра
  (`selection._matches` делает то же для селекторов).
- Оснастка стенда: `add_card`, атрибуты `CARDS` и `MODEL` у `InferenceStandCase`.

## Тесты

- `tests/stand/inference/test_cards_stand.py` — 15; до кода красные все: карточка даёт выборку; без карточки — не
  передаётся; провайдер бьёт запись оператора, та бьёт карточку, регулировка бьёт всех, надбавка — поверх карточки;
  источники `model` / `card`; база GUI из карточки; свой файл раньше встроенной базы; пять видов битой карточки
  останавливают модуль; встроенная база цела; имя поставщика `Qwen/Qwen3-Coder-30B-A3B-Instruct` находит свою карточку.
- Стенд инференса — 208 тестов, зелёные. Линтер — 0 нарушений; SPDX, реестры, сторож — чисто.

## Чеклист

- ✓ ТЗ и маркер закоммичены до кода; ✓ тесты до кода; ✓ ядро не тронуто; ✓ JSON/base64 — нет; ✓ внешний мир —
  только актами (`fs.file.read` в `init`); ✓ коммиты от VBDUnit; отчёт по `general-coding` §11.
